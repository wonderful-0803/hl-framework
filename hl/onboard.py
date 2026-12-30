"""Turn an agent-reviewed decision and evidence into a local, versioned experiment."""

from __future__ import annotations

import ast
import json
import math
import shutil
import tempfile
from importlib.resources import files
from pathlib import Path

from .discovery import BLOCKED, source_file
from .engine import Experiment, description
from .io import (
    Invalid,
    atomic,
    checked_copy,
    checksum,
    digest_tree,
    encode,
    inside,
    label,
    lock,
    read,
    require,
    sha,
    write,
)
from .model import budget, contract, leader
from .protocol import validate
from .view import brief, html

DEFAULT_BUDGET = dict(candidates=3, calls=8, timeout_s=30, jobs=1)
KEYS = {
    "name",
    "goal",
    "why",
    "oracle",
    "sources",
    "entry",
    "support",
    "tests",
    "checks",
    "dev",
    "gate",
    "budget",
    "native",
}


def collect(root, plan):
    paths = {}
    for section in ("sources", "support", "tests"):
        names = plan.get(section, [])
        require(
            isinstance(names, list) and (names or section != "sources"), "sources 至少需要一个明确的文件"
        )
        for name in names:
            p = source_file(root, name)
            require(name not in paths, "来源路径重复")
            paths[name] = dict(
                role=section, sha256=sha(p.read_bytes()), executable=p.stat().st_mode & 0o111
            )
    return paths


def signature(x):
    # JSON numbers 1 and 1.0 denote the same public input. Booleans are distinct.
    if isinstance(x, list):
        return [signature(t) for t in x]
    if isinstance(x, dict):
        return {k: signature(v) for k, v in x.items()}
    if isinstance(x, float):
        require(math.isfinite(x), "不能使用无穷值")
        if x.is_integer():
            return int(x)
    return x


def extract(root, names, entry):
    """Read only explicitly authorized, top-level Python asserts with literal arguments."""
    require(entry["kind"] == "python" and isinstance(names, list), "assertions 仅支持 Python")
    module = Path(entry["path"]).with_suffix("").as_posix().replace("/", ".")
    rows = []
    for file in names:
        path = source_file(root, file)
        require(path.stat().st_size < 256 * 1024, "测试过大，请使用原生评测")
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, RecursionError) as exc:
            raise Invalid("无法解析公开测试") from exc
        aliases = {
            a.asname or a.name
            for n in tree.body
            if isinstance(n, ast.ImportFrom) and n.level == 0 and n.module == module
            for a in n.names
            if a.name == entry["symbol"]
        }
        for node in tree.body:
            body = (
                [node]
                if isinstance(node, ast.Assert)
                else (
                    node.body
                    if isinstance(node, ast.FunctionDef)
                    and node.name.startswith("test")
                    and not node.decorator_list
                    else []
                )
            )
            for stmt in body:
                if not isinstance(stmt, ast.Assert) or not isinstance(stmt.test, ast.Compare):
                    continue
                test = stmt.test
                call = test.left
                if (
                    len(test.ops) != 1
                    or not isinstance(test.ops[0], ast.Eq)
                    or not isinstance(call, ast.Call)
                    or call.keywords
                    or not isinstance(call.func, ast.Name)
                    or call.func.id not in aliases
                ):
                    continue
                try:
                    args = [ast.literal_eval(arg) for arg in call.args]
                    expected = ast.literal_eval(test.comparators[0])
                    row = dict(input=args, expected=expected, group="public-test")
                    if json.loads(encode(row)) == row:
                        rows.append(row)
                except (TypeError, ValueError, RecursionError):
                    continue
    require(rows, "没有找到对应的字面量断言。可提供有依据的样本或改用原生评测。")
    return rows


def cases(root, folder, spec, entry, used):
    if isinstance(spec, dict) and set(spec) in ({"assertions"}, {"assertions", "extra"}):
        extra = spec.get("extra", [])
        require(isinstance(extra, list), "extra 必须是数组")
        spec = extract(root, spec["assertions"], entry) + extra
    elif isinstance(spec, dict) and set(spec) == {"file"}:
        p = inside(folder, spec["file"])
        require(p.is_file() and p.suffix == ".json", "需要样本 JSON 数组文件")
        require(p.stat().st_size <= 16 * 1024 * 1024, "样本文件过大，请使用原生评测")
        spec = read(p)
    require(isinstance(spec, list) and spec, "需要非空样本，不能用演示题替代项目反馈")
    rows = []
    keys = []
    for i, case in enumerate(spec):
        require(
            isinstance(case, dict)
            and {"input", "expected"} <= case.keys() <= {"input", "expected", "id", "group", "required"},
            "样本需要 input 和 expected",
        )
        require(entry["kind"] == "command" or isinstance(case["input"], list), "函数输入应为位置参数数组")
        key = checksum(signature(case["input"]))
        require(key not in used, "样本输入重复或开发组与验收组重叠")
        used.add(key)
        keys.append(key)
        row = {"id": f"sample-{i + 1}", "group": "all", "required": False, **case}
        require(
            type(row["required"]) is bool
            and all(isinstance(row[k], str) and 0 < len(row[k]) <= 256 for k in ("id", "group")),
            "样本元数据不合法",
        )
        rows.append(row)
    require(len({x["id"] for x in rows}) == len(rows), "样本 id 重复")
    return dict(
        dataset="set-" + checksum(sorted(keys))[:24],
        count=len(rows),
        cases=rows,
    )


def argv(cmd):
    require(
        isinstance(cmd, list) and cmd and all(isinstance(a, str) and a for a in cmd),
        "命令需要非空 argv 数组",
    )


def bind(root, folder, plan, dst):
    entry = plan.get("entry")
    require(
        isinstance(entry, dict) and entry.get("kind") in ("python", "node", "command"),
        "需要 python、node、command 入口或 native 适配器",
    )
    kind = entry["kind"]
    if kind == "command":
        require(set(entry) == {"kind", "argv"}, "command 需要 argv 数组")
        argv(entry["argv"])
    else:
        require(
            set(entry) == {"kind", "path", "symbol"}
            and entry["path"] in plan["sources"]
            and isinstance(entry["symbol"], str)
            and entry["symbol"],
            "入口文件必须在 sources 中，函数名不能为空",
        )
    checks = plan.get("checks", [])
    require(isinstance(checks, list), "checks 必须是命令数组的列表")
    for cmd in checks:
        argv(cmd)
    require(not plan.get("tests") or checks, "tests 需要对应的 checks")
    seen = set()
    for split in ["dev", "gate"]:
        if split == "gate" and plan.get("gate") is None:
            continue
        write(dst / "data" / split / "manifest.json", cases(root, folder, plan.get(split), entry, seen))
    adapter = files("hl").joinpath("adapters")
    for filename in ["evaluate.py"] + {"python": ["call.py"], "node": ["call.mjs"], "command": []}[kind]:
        atomic(dst / "judge" / filename, adapter.joinpath(filename).read_text(encoding="utf-8"))
    write(dst / "judge/binding.json", dict(entry=entry, sources=plan["sources"], checks=checks))
    return validate(
        dict(
            schema=1,
            name=plan["name"],
            goal=plan["goal"],
            budget=plan.get("budget", DEFAULT_BUDGET),
            command=["{python}", "-I", "-B", "evaluate.py"],
            objective=dict(key="correct", direction="max"),
            guards=dict(correct="max"),
        )
    )


def native(folder, plan, dst):
    require(
        plan.keys() <= {"name", "goal", "oracle", "why", "sources", "native"}, "native 使用独立的评测配置"
    )
    src = inside(folder, plan["native"])
    cfg = validate(read(inside(src, "hl.json")))
    require(not inside(src, "judge/provenance.json").exists(), "judge/provenance.json 由框架生成")
    require(
        cfg["name"] == plan["name"] and cfg["goal"] == plan["goal"], "原生配置与提案的 name 或 goal 不一致"
    )
    for part in ["judge", "data/dev", "data/gate"]:
        origin = inside(src, part)
        if part == "data/gate" and not origin.exists():
            continue
        checked_copy(origin, dst / part, digest_tree(origin))
    return cfg


def materialize(root, planpath, plan, paths, dst):
    for name, info in paths.items():
        base = {"sources": "baseline", "support": "judge/support", "tests": "judge/tests"}[info["role"]]
        target = dst / base / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_file(root, name), target)
        require(sha(target.read_bytes()) == info["sha256"], "源文件在接入期间改变")
    build = (
        native(planpath.parent, plan, dst) if "native" in plan else bind(root, planpath.parent, plan, dst)
    )
    write(dst / "hl.json", build)
    decision = dict(
        why=plan["why"], oracle=plan["oracle"], files=paths, dev_only=not (dst / "data/gate").exists()
    )
    write(dst / "judge/provenance.json", decision)
    write(dst / "onboard.json", dict(schema=1, plan=checksum(plan), **decision))
    manifest = "\n".join(f"- `{n}` · {v['role']}" for n, v in paths.items())
    atomic(
        dst / "DECISION.md",
        f"# {plan['name']}\n\n{plan['goal']}\n\n{plan['why']}\n\n依据　{plan['oracle']}\n\n{manifest}\n",
    )
    atomic(dst / "AGENTS.md", files("hl").joinpath("instructions.md").read_text("utf-8"))
    atomic(dst / ".gitignore", "*\n")
    contract(dst, "gate")


def onboard(root, planpath, out):
    root = root.resolve(strict=True)
    require(root.is_dir(), "需要项目目录")
    planpath = planpath.resolve(strict=True)
    plan = read(planpath)
    require(isinstance(plan, dict) and plan.keys() <= KEYS, "未知接入字段")
    name = label(plan.get("name"))
    require(name not in BLOCKED and name != "dev", "不能用保留目录名作为目标")
    for key in ("goal", "why", "oracle"):
        description(plan.get(key))
    paths = collect(root, plan)
    if out is None:
        out = inside(root, ".hl-lab/" + name)
    else:
        out = out.absolute()
        require(
            out.resolve() == out and not out.is_relative_to(root / ".git"),
            "不允许写入链接或 Git 元数据目录",
        )
    parent = out.parent
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=parent, prefix=".onboarding-") as d:
        stage = Path(d)
        materialize(root, planpath, plan, paths, stage)
        if out.exists():
            require(
                (out / "onboard.json").is_file() and not (out / "onboard.json").is_symlink(),
                f"目标已存在，不覆盖 {out}",
            )
            require(
                read(out / "onboard.json") == read(stage / "onboard.json")
                and digest_tree(out / "baseline") == digest_tree(stage / "baseline")
                and contract(out, "gate") == contract(stage, "gate"),
                "已有实验或源文件已变化，先检查 status 和 DECISION.md，不覆盖已有目录",
            )
        else:
            # Reserve the final path atomically. Never replace a pre-existing directory.
            out.mkdir(mode=0o700)
            for part in stage.iterdir():
                part.rename(out / part.name)
    with lock(out / ".hl"):
        j = Experiment(out)
        resumed = bool(j.state["rounds"])
        if not resumed:
            j.start()
        result = dict(
            lab=str(out),
            resumed=resumed,
            status=brief(j),
            baseline=j.current["trials"][0],
            dev_only=j.current["spec"]["gate"].get("missing", False),
        )
        return result, 1 if j.current["phase"] == "inconclusive" else 0


def first(j, plan=None, jobs=1):
    """Finish one development round. Re-entry can never spend a second gate."""
    if not j.state["rounds"]:
        j.start()
    r = j.current
    require(not any(t["status"] == "running" for t in r["trials"]), "请先核实中断并 recover")
    if r["phase"] == "open":
        j.check("open")
        if plan is not None:
            j.batch(read(inside(j.root, plan)), jobs)
        trials = [t for t in r["trials"] if t["kind"] == "candidate"]
        require(trials, "尚未试验。请从 context 提案，先执行 trial 或 first --plan 文件")
        best = leader(r)
        if not any(t["status"] == "done" for t in trials):
            raise Invalid("候选均未完成评测。请查看 status 中的错误，不能当作无改进")
        if not best:
            j.close("候选未达到开发改进条件，保留当前稳定版。")
        else:
            repeats = [t for t in r["trials"] if t["kind"] == "replay" and t["digest"] == best["digest"]]
            if not repeats:
                needed = 1 if r["spec"]["gate"].get("missing") else 3
                require(budget(r)["remaining_calls"] >= needed, "复测和验收预算不足。请检查记录后 close。")
                repeats = j.replay(best["name"])
            if any(t["status"] != "done" or j.rows(t) != j.rows(best) for t in repeats):
                j.close("开发复测不一致，停止验收。")
            elif r["spec"]["gate"].get("missing"):
                j.close("仅有开发证据，缺少独立验收数据。保留原稳定版。")
            else:
                j.freeze(best["name"])
    if r["phase"] == "frozen":
        j.accept()
    checked = j.audit()
    report = j.home / "report.html"
    atomic(report, html(j))
    result = dict(
        status=brief(j),
        audit=checked,
        report=str(report),
        reason=r.get("reason"),
        scores=[
            {k: t.get(k) for k in ("kind", "name", "status", "split")}
            | {
                "n": t.get("result", {}).get("n"),
                "verdict": t.get("result", {}).get("verdict"),
                "totals": t.get("result", {}).get("totals"),
            }
            for t in r["trials"]
        ],
    )
    error = r["phase"] == "inconclusive" or r.get("reason", "").startswith("开发复测不一致")
    return result, 1 if error else (3 if r["phase"] == "rejected" else 0)
