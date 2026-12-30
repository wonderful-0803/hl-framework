"""Copied into an onboarded lab. Never place answers on a policy command line."""

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def finite(x):
    if isinstance(x, dict):
        return all(finite(v) for v in x.values())
    if isinstance(x, list):
        return all(finite(v) for v in x)
    return not isinstance(x, float) or math.isfinite(x)


def equal(a, b):
    if type(a) is not type(b):
        return type(a) in (int, float) and type(b) in (int, float) and a == b
    if isinstance(a, list):
        return len(a) == len(b) and all(equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(equal(v, b[k]) for k, v in a.items())
    return a == b


def unique_keys(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("返回了重复 JSON 字段")
    return result


def execute(argv, cwd, payload=...):
    args = [sys.executable if v == "{python}" else v for v in argv]
    env = os.environ.copy()
    env["HOME"] = env["TMPDIR"] = str(cwd)
    proc = subprocess.run(
        args,
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        input=b"" if payload is ... else json.dumps(payload, ensure_ascii=False).encode(),
    )
    if proc.returncode:
        detail = (proc.stderr or proc.stdout).decode(errors="replace")
        raise RuntimeError(f"{Path(args[0]).name} exit={proc.returncode} {detail[-600:]}")
    return proc.stdout


def main():
    msg = json.load(sys.stdin)
    config = json.loads(Path("binding.json").read_text())
    meta = json.loads((Path(msg["data"]) / "manifest.json").read_text())
    root = Path(msg["policy"])
    changed = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    if changed != set(config["sources"]):
        raise ValueError("候选文件清单与接入范围不符")
    target = config["entry"]
    kind = target["kind"]
    if kind == "python":
        command = ["{python}", "-I", "-B", str(Path("call.py").resolve()), target["path"], target["symbol"]]
    elif kind == "node":
        command = ["node", str(Path("call.mjs").resolve()), target["path"], target["symbol"]]
    else:
        command = target["argv"]
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        here = Path(tmp)

        def stage(path, testing=False):
            shutil.copytree(root, path)
            for name in ("support", "tests") if testing else ("support",):
                if Path(name).exists():
                    shutil.copytree(name, path, dirs_exist_ok=True)

        for i, cmd in enumerate(config["checks"]):
            checkout = here / f"check-{i}"
            stage(checkout, True)
            execute(cmd, checkout)
        for case in meta["cases"]:
            checkout = here / "app"
            stage(checkout)
            reply = execute(command, checkout, case["input"])
            if len(reply) > 1024 * 1024:
                raise ValueError("单例输出过大，请缩减返回值或使用项目评测器")
            actual = json.loads(reply, object_pairs_hook=unique_keys)
            if not finite(actual):
                raise ValueError("非有限输出")
            correct = equal(actual, case["expected"])
            rows.append(
                dict(
                    id=case["id"],
                    group=case["group"],
                    ok=correct or not case["required"],
                    metrics=dict(correct=int(correct)),
                    action=actual,
                    evidence=dict(input=case["input"], expected=case["expected"]),
                )
            )
            shutil.rmtree(checkout)
    print(json.dumps(dict(schema=1, rows=rows), allow_nan=False, ensure_ascii=False))


if __name__ == "__main__":
    main()
