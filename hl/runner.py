"""Subprocess boundary for local, trusted evaluators and optional proposal tools."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from .io import Invalid, checked_copy, digest_tree, encode, parse, require
from .protocol import normalize

MAX_RESULT = 16 * 1024 * 1024


def invoke(args, cwd, message, timeout, allowed=(), private=False):
    env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL", "TZ", *allowed) if k in os.environ}
    env.update(HOME=str(cwd), TMPDIR=str(cwd), PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1")
    args = [sys.executable if a == "{python}" else a for a in args]
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        p = subprocess.Popen(
            args, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=out, stderr=err, start_new_session=True
        )
        try:
            p.communicate((encode(message) + "\n").encode(), timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            raise Invalid(f"超时 {timeout} s") from exc
        finally:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            p.wait()
        if p.returncode != 0:
            err.seek(max(0, err.tell() - 1200))
            reason = "" if private else err.read().decode(errors="replace")
            raise Invalid(f"外部命令失败 ({p.returncode}) {reason}".rstrip())
        require(out.tell() <= MAX_RESULT, "结果超过 16 MiB，请在评测器中压缩证据")
        out.seek(0)
        return parse(out.read().decode("utf-8"))


def evaluate(root, cfg, spec, split, store, digest):
    private = split == "gate"
    data = spec[split]
    with tempfile.TemporaryDirectory(prefix="hl-eval-") as t:
        box = Path(t)
        judge, policy, dataset = box / "judge", box / "policy", box / "data"
        checked_copy(root / "judge", judge, spec["judge"])
        checked_copy(root / "data" / data["name"], dataset, data["digest"])
        checked_copy(store / digest, policy, digest)
        request = dict(schema=1, policy=str(policy), data=str(dataset))
        raw = invoke(
            cfg["command"], judge, request, cfg["budget"]["timeout_s"], cfg.get("env", ()), private=private
        )
        for path, expected in [(policy, digest), (dataset, data["digest"]), (judge, spec["judge"])]:
            require(digest_tree(path) == expected, f"执行改写了临时输入 {path.name}")
        return normalize(raw, cfg, data["count"], private)


def propose(root, spec, store, parent, message, dest):
    """A backend writes a full policy tree, never receives the gate or its results."""
    with tempfile.TemporaryDirectory(prefix="hl-propose-") as t:
        box = Path(t)
        checked_copy(root / "agent", box / "agent", spec["agent"])
        checked_copy(store / parent, box / "parent", parent)
        (box / "candidate").mkdir()
        msg = dict(message, parent_dir=str(box / "parent"), output=str(box / "candidate"))
        result = invoke(spec["agent_command"], box / "agent", msg, spec["config"]["budget"]["timeout_s"])
        checked_copy(box / "candidate", dest, digest_tree(box / "candidate"))
        return result
