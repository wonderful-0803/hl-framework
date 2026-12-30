"""Usage: python3 -m hl --help"""

from __future__ import annotations

import argparse
import os
import sys
from importlib.resources import files
from pathlib import Path

from . import __version__
from .discovery import scan
from .engine import Experiment
from .io import atomic, encode, inside, lock, read, require
from .onboard import first, onboard
from .view import brief, html, line, markdown


def init(folder, template):
    require(not folder.exists(), f"目标已存在 {folder}，请指定新目录")

    def unpack(src, dst):
        dst.mkdir(parents=True, exist_ok=False)
        for node in src.iterdir():
            if node.name == "__pycache__":
                continue
            path = dst / node.name
            if node.is_dir():
                unpack(node, path)
            else:
                path.write_bytes(node.read_bytes())

    unpack(files("hl").joinpath("templates").joinpath(template), folder)
    atomic(folder / ".gitignore", ".hl/\n__pycache__/\n")
    atomic(folder / "AGENTS.md", files("hl").joinpath("instructions.md").read_text("utf-8"))


def parser():
    p = argparse.ArgumentParser(prog="hl", description="HL Framework · 本地策略实验")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("-p", "--project", type=Path, default=Path("."), help="项目目录，默认当前目录")
    p.add_argument("--json", action="store_true", help="输出机器可读结果")
    s = p.add_subparsers(dest="action", required=True)

    def cmd(key, help):
        return s.add_parser(key, help=help, description=help)

    a = cmd("scan", "只读发现候选决策、测试与已有实验，不运行项目代码")
    a.add_argument("source", nargs="?", type=Path)
    a.add_argument("--limit", type=int, default=12)
    a = cmd("onboard", "按已核对的计划建实验并运行基线。省略 --plan 时只读扫描")
    a.add_argument("source", nargs="?", type=Path)
    a.add_argument("--plan", type=Path)
    a.add_argument("--out", type=Path, help="独立实验目录，默认 .hl-lab/<name>")
    a = cmd("first", "复测开发领先版本，按条件验收一次并生成审计报告")
    a.add_argument("--plan", help="可选，实验目录内的候选提案列表")
    a.add_argument("--jobs", type=int, default=1)
    a = cmd("init", "在新目录生成可运行项目")
    a.add_argument("directory", type=Path)
    a.add_argument("--template", choices=["cache", "starter"], default="cache")
    a = cmd("demo", "在新目录执行缓存示例，复核并生成离线报告")
    a.add_argument("directory", type=Path)
    a = cmd("start", "锁定实验协议并复测基线")
    a.add_argument("--gate", default="gate", help="data 下未使用的验收组名")
    a = cmd("trial", "快照并实测一个候选")
    a.add_argument("name")
    a.add_argument("--parent", default="stable")
    for k in ("hypothesis", "probe", "reject"):
        a.add_argument("--" + k, required=True)
    a = cmd("batch", "从相同基线评测 JSON 提案列表")
    a.add_argument("plan")
    a.add_argument("--jobs", type=int, default=1)
    a = cmd("loop", "调用本地提案程序，根据开发反馈逐次迭代")
    a.add_argument("--steps", type=int, default=1)
    cmd("replay", "用快照复测开发集").add_argument("name", nargs="?", default="stable")
    cmd("freeze", "锁定待验收的改进版本").add_argument("name", nargs="?", default="auto")
    cmd("accept", "消耗一次验收组，配对检验冻结版本")
    cmd("close", "停止当前轮，保留原稳定版").add_argument("reason")
    cmd("recover", "登记意外中断，不重试已用验收组")
    cmd("audit", "校验历史快照和成绩，复算决策")
    cmd("status", "读取 HS 记忆")
    cmd("context", "导出开发记录供下一次提案")
    a = cmd("note", "保存经验或显式导入一条可迁移假说")
    a.add_argument("file", type=Path)
    a = cmd("export-note", "仅导出指定经验，不导出项目代码与记录")
    a.add_argument("number", type=int)
    a.add_argument("file", type=Path)
    a = cmd("restore", "恢复策略到不存在的新目录")
    a.add_argument("name")
    a.add_argument("directory", type=Path)
    a = cmd("report", "生成可离线打开的实验报告")
    a.add_argument("output", type=Path, nargs="?")
    return p


def run(args):
    action = args.action
    if action in ("scan", "onboard"):
        source = (args.source or args.project).resolve(strict=True)
        if action == "scan":
            return scan(source, args.limit), 0
        if not args.plan:
            require(not args.out, "指定 --out 时需要 --plan")
            return scan(source), 0
        return onboard(source, args.plan, args.out)
    if action == "init":
        init(args.directory, args.template)
        return dict(directory=str(args.directory), template=args.template), 0
    if action == "demo":
        init(args.directory, "cache")
        with lock(args.directory.resolve() / ".hl"):
            j = Experiment(args.directory.resolve())
            trials = j.start()
            if j.current["phase"] == "open":
                trials += j.loop(3)
            if any(t["status"] == "error" for t in trials):
                return dict(error="演示执行失败，请查看项目 .hl/HS.md"), 1
            j.freeze()
            j.accept()
            checked = j.audit()
            report = j.home / "report.html"
            atomic(report, html(j))
            return dict(
                report=str(report),
                audit=checked,
                dev=[t["result"]["totals"] for t in trials],
                gate=[t.get("result", {}).get("totals") for t in j.current["trials"][-2:]],
                status=brief(j),
            ), 0 if j.current["phase"] == "accepted" else 1
    root = args.project.resolve(strict=True)
    require(root.is_dir() and (root / "hl.json").is_file(), "请使用 -p 指定包含 hl.json 的项目")
    with lock(root / ".hl"):
        j = Experiment(root)
        if action == "first":
            return first(j, args.plan, args.jobs)
        if action == "start":
            runs = j.start(args.gate)
        elif action == "trial":
            runs = j.batch(
                [{k: getattr(args, k) for k in ("name", "parent", "hypothesis", "probe", "reject")}]
            )
        elif action == "batch":
            runs = j.batch(read(inside(root, args.plan)), args.jobs)
        elif action == "loop":
            runs = j.loop(args.steps)
        elif action == "replay":
            runs = j.replay(args.name)
        elif action == "freeze":
            return j.freeze(args.name), 0
        elif action == "accept":
            runs = j.accept()
        elif action == "close":
            j.close(args.reason)
            return brief(j), 0
        elif action == "audit":
            return j.audit(), 0
        elif action == "status":
            return brief(j) if args.json else markdown(j), 0
        elif action == "context":
            return j.context(), 0
        elif action == "recover":
            j.recover()
            return brief(j), 0
        elif action == "export-note":
            require(1 <= args.number <= len(j.state["notes"]), "经验序号从 1 开始")
            require(not args.file.exists() and not args.file.is_symlink(), "请指定不存在的新路径")
            note = j.state["notes"][args.number - 1]
            atomic(
                args.file,
                encode(
                    {k: note[k] for k in ("trigger", "check", "boundary", "counterexample")}, pretty=True
                )
                + "\n",
            )
            return dict(note=str(args.file)), 0
        elif action == "restore":
            return j.restore(args.name, args.directory), 0
        elif action == "note":
            j.remember(read(args.file))
            return j.state["notes"][-1], 0
        elif action == "report":
            j.audit()
            dest = args.output or j.home / "report.html"
            if args.output:
                require(not dest.exists() and not dest.is_symlink(), "请指定新的报告路径")
            atomic(dest, html(j))
            return dict(report=str(dest)), 0
        status = brief(j)
        if args.json:
            data = dict(status=status, trials=runs)
        else:
            data = "\n".join(
                line(t, j.current["spec"]) + ("  " + t["error"] if "error" in t else "") for t in runs
            )
            data += f"\n{status['phase']}  stable={(status['stable'] or {}).get('name')}  leader={status['leader']}"
        if any(t["status"] == "error" for t in runs) or status["phase"] == "inconclusive":
            return data, 1
        return data, 3 if action == "accept" and status["phase"] == "rejected" else 0


def main():
    os.umask(0o077)
    args = parser().parse_args()
    try:
        result, status = run(args)
        print(result if isinstance(result, str) else encode(result, pretty=not args.json))
        return status
    except (ValueError, KeyError, TypeError, OSError, OverflowError, StopIteration) as e:
        msg = str(e) or type(e).__name__
        print(encode(dict(error=msg)) if args.json else f"hl · {msg}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("实验中断。请检查状态，必要时执行 recover。", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
