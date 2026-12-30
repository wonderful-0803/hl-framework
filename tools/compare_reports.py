"""Combine audited journals into a single offline report."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hl.engine import Experiment
from hl.io import atomic, encode, lock, require
from hl.view import WORDS, brief

p = argparse.ArgumentParser()
p.add_argument("output", type=Path)
p.add_argument("projects", nargs="+", type=Path)
args = p.parse_args()
items = []
for folder in args.projects:
    with lock(folder.resolve() / ".hl"):
        j = Experiment(folder.resolve())
        j.audit()
        items.append(dict(state=j.state, status=brief(j), words=WORDS))
template = (Path(__file__).resolve().parents[1] / "hl/report.html").read_text()
require(not args.output.exists(), "使用新路径写入合并报告")
atomic(
    args.output,
    template.replace("/*DATA*/", encode(dict(items=items)).replace("<", "\\u003c").replace(">", "\\u003e")),
)
