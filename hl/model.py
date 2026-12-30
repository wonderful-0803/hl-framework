"""Small experiment manifest plus an atomic append-by-round journal."""

from __future__ import annotations

import os
import platform

from . import __version__
from .io import Invalid, atomic, checksum, digest_tree, encode, inside, label, read, require, utc, write
from .protocol import compare, improves, normalize, rank, validate


def split_info(root, name):
    directory = inside(root, "data/" + label(name))
    stamp = digest_tree(directory)
    meta = read(directory / "manifest.json")
    require(
        isinstance(meta, dict) and type(meta.get("count")) is int and meta["count"] > 0,
        f"{name} 需要 manifest.json 中的正整数 count",
    )
    content = digest_tree(directory, manifest_without_id=True)
    return dict(
        name=name, count=meta["count"], dataset=label(meta.get("dataset")), digest=stamp, content=content
    )


def contract(root, gate):
    cfg = validate(read(root / "hl.json"))
    dev = split_info(root, "dev")
    provenance = root / "judge/provenance.json"
    if (
        gate == "gate"
        and not inside(root, "data/gate").exists()
        and provenance.is_file()
        and not provenance.is_symlink()
        and read(provenance).get("dev_only") is True
    ):
        gate = dict(name="gate", dataset="未提供", missing=True)
    else:
        gate = split_info(root, gate)
        require(
            dev["dataset"] != gate["dataset"] and dev["content"] != gate["content"], "开发与验收必须分开"
        )
    env = {k: os.environ.get(k) for k in cfg.get("env", [])}
    result = dict(
        config=cfg,
        judge=digest_tree(inside(root, "judge")),
        dev=dev,
        gate=gate,
        host=dict(
            framework=__version__,
            python=platform.python_version(),
            system=platform.system(),
            arch=platform.machine(),
            environment=checksum(env),
        ),
    )
    if (root / "agent").exists():
        cmd = read(root / "agent" / "command.json")
        require(
            isinstance(cmd, list) and cmd and all(isinstance(a, str) and a for a in cmd),
            "agent/command.json 必须是参数数组",
        )
        result.update(agent=digest_tree(inside(root, "agent")), agent_command=cmd)
    return result


def leader(r):
    eligible = [
        t
        for t in r["trials"]
        if t["kind"] == "candidate" and t["status"] == "done" and improves(t["result"])
    ]
    return max(eligible, key=lambda t: rank(t["result"]), default=None)


def budget(r):
    trials, cap = r["trials"], r["spec"]["config"]["budget"]
    n = sum(t["kind"] == "candidate" for t in trials)
    calls = sum(t["kind"] != "proposal" for t in trials)
    return dict(
        candidates=n,
        calls=calls,
        proposals=len(trials) - calls,
        remaining_candidates=cap["candidates"] - n,
        remaining_calls=cap["calls"] - calls,
        seconds=round(sum(t.get("seconds", 0) for t in trials), 4),
    )


class Journal:
    def __init__(self, root):
        self.root, self.home = root, root / ".hl"
        self.store = self.home / "snapshots"
        self.path = self.home / "state.json"
        self.state = dict(schema=1, rounds=[], notes=[], stable=None)
        if self.path.exists():
            item = read(self.path)
            require(item["sha256"] == checksum(item["state"]), "状态文件校验失败")
            self.state = item["state"]
            require(self.state.get("schema") == 1, "状态版本不匹配")

    @property
    def current(self):
        require(self.state["rounds"], "先执行 start")
        return self.state["rounds"][-1]

    def persist(self):
        write(self.path, dict(state=self.state, sha256=checksum(self.state)))
        events = [dict(round=r["number"], **t) for r in self.state["rounds"] for t in r["trials"]]
        atomic(self.home / "trials.jsonl", "".join(encode(t) + "\n" for t in events))
        from .view import markdown

        atomic(self.home / "HS.md", markdown(self))

    def check(self, *phases):
        r = self.current
        require(not any(t["status"] == "running" for t in r["trials"]), "有中断的记录，请先 recover")
        require(not phases or r["phase"] in phases, f"当前阶段 {r['phase']}，操作不适用")
        require(
            r["spec"] == contract(self.root, r["spec"]["gate"]["name"]),
            "评价协议、环境、数据或工具有变，恢复原版本或 close 后用新组 start",
        )
        return r

    def find(self, name):
        if name == "stable":
            require(self.state["stable"], "尚无通过的稳定版")
            return self.state["stable"]
        for r in reversed(self.state["rounds"]):
            for t in r["trials"]:
                if t.get("name") == name and t["kind"] in ("candidate", "baseline"):
                    return {"name": name, "digest": t["digest"]}
        raise Invalid(f"未知版本 {name}")

    def rows(self, trial):
        data = read(self.home / "runs" / (label(trial["id"]) + ".json"))
        require(checksum(data) == trial["proof"], f"证据摘要错误 {trial['id']}")
        return data["rows"]

    def recover(self):
        r = self.current
        active = [t for t in r["trials"] if t["status"] == "running"]
        require(active, "没有待恢复的中断")
        for t in active:
            t.update(status="error", error="interrupted", finished=utc())
        if r["phase"] in ("testing", "starting"):
            r["phase"] = "inconclusive"
        self.persist()

    def audit(self):
        require(self.state["rounds"], "尚无实验记录")
        stable, used, total, seen = None, set(), 0, set()
        errors = 0
        for r in self.state["rounds"]:
            spec = r["spec"]
            cfg = validate(spec["config"])
            require(r["contract"] == checksum(spec), "协议摘要错误")
            refs = {}
            costs = budget(r)
            require(costs["remaining_candidates"] >= 0 and costs["remaining_calls"] >= 0, "超支记录")
            for t in r["trials"]:
                require(t["id"] not in seen and t["status"] in ("done", "error"), "重复或未完成的记录")
                seen.add(t["id"])
                if t["kind"] == "proposal":
                    continue
                total += 1
                require(digest_tree(self.store / t["digest"]) == t["digest"], "候选快照损坏")
                if t["status"] == "error":
                    errors += 1
                    continue
                rows = normalize(dict(schema=1, rows=self.rows(t)), cfg, spec[t["split"]]["count"])
                base = refs[t["reference"]] if t["reference"] else None
                require(compare(base, rows, cfg) == t["result"], f"复算不一致 {t['id']}")
                refs[t["id"]] = rows
            first = r["trials"][0]
            if stable:
                require(
                    (first["name"], first["digest"]) == (stable["name"], stable["digest"]), "跨轮基线不匹配"
                )
            if first["status"] == "done" and first["result"]["verdict"] == "baseline":
                stable = dict(name=first["name"], digest=first["digest"])
            if r.get("consumed"):
                require(not spec["gate"].get("missing"), "未提供验收数据，不能晋级")
                key = spec["gate"]["dataset"]
                require(key not in used, "重复验收")
                used.add(key)
                a, b = r["trials"][-2:]
                require(
                    a["kind"] == "gate-base"
                    and b["kind"] == "gate-choice"
                    and a["digest"] == first["digest"]
                    and b["digest"] == r["frozen"]["digest"],
                    "验收版本不匹配",
                )
                candidate = next(t for t in r["trials"] if t["id"] == r["frozen"]["id"])
                require(
                    improves(candidate["result"]) and candidate["digest"] == b["digest"], "冻结版本错误"
                )
                verdict = b.get("result", {}).get("verdict", "invalid")
                decision = (
                    "inconclusive"
                    if verdict == "invalid"
                    else ("accepted" if improves(b["result"]) else "rejected")
                )
                require(r["phase"] == decision, "验收结论不一致")
                if decision == "accepted":
                    stable = dict(name=b["name"], digest=b["digest"])
        require(stable == self.state["stable"], "稳定版本链不一致")
        return dict(verified=total - errors, errors=errors, rounds=len(self.state["rounds"]), stable=stable)
