"""Explicit freeze before the one-use acceptance comparison."""

from __future__ import annotations

import concurrent.futures as futures
import tempfile
import time
from pathlib import Path

from . import runner
from .io import checked_copy, checksum, inside, label, require, snapshot, utc, write
from .model import Journal, budget, contract, leader
from .protocol import compare, improves

RESERVED = {"stable", "auto", "base"}
TERMINAL = {"accepted", "rejected", "closed", "inconclusive"}


def description(value):
    require(isinstance(value, str) and 0 < len(value.strip()) <= 2000, "请填入简短的非空实验说明")
    return value.strip()


class Experiment(Journal):
    def start(self, gate="gate"):
        if self.state["rounds"]:
            require(self.current["phase"] in TERMINAL, "上一轮尚未结束")
            self.audit()
        spec = contract(self.root, gate)
        for previous in self.state["rounds"]:
            if spec["gate"].get("missing"):
                break
            old = previous["spec"]
            for data in [old["dev"], old["gate"]] if previous.get("consumed") else [old["dev"]]:
                require(
                    data["dataset"] != spec["gate"]["dataset"] and data["digest"] != spec["gate"]["digest"],
                    "已用数据不能再次验收，提供新数据后用 start --gate NAME",
                )
                require(
                    not data.get("content") or data["content"] != spec["gate"]["content"],
                    "仅重命名不能产生新验收组",
                )
        base = self.state["stable"]
        if not base:
            base = dict(name="base", digest=snapshot(self.home, inside(self.root, "baseline")))
        r = dict(
            number=len(self.state["rounds"]) + 1,
            phase="starting",
            spec=spec,
            contract=checksum(spec),
            created=utc(),
            trials=[],
            consumed=False,
        )
        self.state["rounds"].append(r)
        t = self._reserve("baseline", base)
        self.persist()
        self._run(t)
        if t.get("result", {}).get("verdict") == "baseline":
            self.state["stable"] = base
            r["phase"] = "open"
        else:
            r["phase"] = "inconclusive"
        self.persist()
        return [t]

    def _reserve(self, kind, policy, ref=None, **fields):
        r = self.current
        t = dict(
            id=f"r{r['number']:03d}-{len(r['trials']) + 1:04d}",
            kind=kind,
            status="running",
            split="gate" if kind.startswith("gate-") else "dev",
            created=utc(),
            reference=ref["id"] if ref else None,
            **policy,
            **fields,
        )
        r["trials"].append(t)
        return t

    def _run(self, t):
        start = time.monotonic()
        r = self.current
        spec, cfg = r["spec"], r["spec"]["config"]
        try:
            rows = runner.evaluate(self.root, cfg, spec, t["split"], self.store, t["digest"])
            require(spec == contract(self.root, spec["gate"]["name"]), "运行期间评估协议变化")
            ref = None
            if t["reference"]:
                base = next(t0 for t0 in r["trials"] if t0["id"] == t["reference"])
                require(base["status"] == "done", "对照执行失败")
                ref = self.rows(base)
            result = compare(ref, rows, cfg)
            proof = {"rows": rows}
            write(self.home / "runs" / (t["id"] + ".json"), proof)
            t.update(status="done", result=result, proof=checksum(proof))
        except Exception as exc:
            error = str(exc)[:1400] if t["split"] == "dev" else "验收执行或数据校验失败，已封存"
            t.update(status="error", error=error)
        finally:
            t.update(finished=utc(), seconds=round(time.monotonic() - start, 5))

    def _allow(self, r, candidates, calls):
        left = budget(r)
        require(candidates <= left["remaining_candidates"], "候选预算不足")
        reserved = 0 if r["spec"]["gate"].get("missing") else 2
        require(calls + reserved <= left["remaining_calls"], "评测预算不足，需保留两次验收调用")

    def batch(self, plans, jobs=1, generated=None):
        r = self.check("open")
        require(isinstance(plans, list) and plans and jobs >= 1, "需要非空候选列表和正并发数")
        require(jobs <= r["spec"]["config"]["budget"]["jobs"], "并发超限")
        self._allow(r, len(plans), len(plans))
        base = r["trials"][0]
        names = set(RESERVED)
        names.update(t["name"] for q in self.state["rounds"] for t in q["trials"])
        digests = {t["digest"] for t in r["trials"] if t["kind"] in ("baseline", "candidate")}
        items = []
        for p in plans:
            keys = {"name", "hypothesis", "probe", "reject"}
            require(isinstance(p, dict) and keys <= p.keys() <= keys | {"source", "parent"}, "候选字段错误")
            name = label(p["name"])
            require(name not in names, f"版本名已使用 {name}")
            parent = self.find(p.get("parent", "stable"))
            notes = {k: description(p[k]) for k in ("hypothesis", "probe", "reject")}
            source = generated or inside(self.root, p.get("source", "candidates/" + name))
            if generated is None:
                require(source.is_relative_to(self.root / "candidates"), "请将策略放在 candidates/ 下")
            digest = snapshot(self.home, source)
            require(digest not in digests, "相同实现请用 replay 复测")
            items.append((dict(name=name, digest=digest), dict(parent=parent["name"], **notes)))
            names.add(name)
            digests.add(digest)
        trials = [self._reserve("candidate", policy, base, **notes) for policy, notes in items]
        self.persist()
        with futures.ThreadPoolExecutor(max_workers=jobs) as pool:
            list(pool.map(self._run, trials))
        self.persist()
        return trials

    def replay(self, name):
        r = self.check("open")
        self._allow(r, 0, 1)
        policy = self.find(name)
        t = self._reserve("replay", policy, r["trials"][0])
        self.persist()
        self._run(t)
        self.persist()
        return [t]

    def freeze(self, name="auto"):
        r = self.check("open")
        require(not r["spec"]["gate"].get("missing"), "未提供独立验收数据，只能完成开发实验")
        self.audit()
        choice = (
            leader(r)
            if name == "auto"
            else next((t for t in r["trials"] if t["kind"] == "candidate" and t["name"] == name), None)
        )
        require(
            choice and choice["status"] == "done" and improves(choice["result"]),
            "没有满足改进与硬约束的候选，保持稳定版",
        )
        for t in r["trials"]:
            if t["kind"] == "replay" and t["digest"] in (choice["digest"], r["trials"][0]["digest"]):
                expected = choice if t["digest"] == choice["digest"] else r["trials"][0]
                require(
                    t["status"] == "done" and self.rows(t) == self.rows(expected),
                    "复测有变化，请调查不确定性后重新开始",
                )
        r.update(frozen={k: choice[k] for k in ("id", "digest", "name")}, phase="frozen", frozen_at=utc())
        self.persist()
        return r["frozen"]

    def accept(self):
        r = self.check("frozen")
        require(not r["spec"]["gate"].get("missing"), "未提供独立验收数据，只能完成开发实验")
        self.audit()
        frozen = r["frozen"]
        require(budget(r)["remaining_calls"] >= 2, "缺少验收预算")
        a = self._reserve("gate-base", self.state["stable"])
        b = self._reserve("gate-choice", dict(name=frozen["name"], digest=frozen["digest"]), a)
        r.update(consumed=True, phase="testing")
        self.persist()  # the set is spent even if the evaluator crashes
        self._run(a)
        if a.get("result", {}).get("verdict") == "baseline":
            self._run(b)
        else:
            b.update(status="error", error="对照失败，取消候选验收", finished=utc(), seconds=0)
        if b["status"] == "error":
            r["phase"] = "inconclusive"
        elif improves(b["result"]):
            self.state["stable"] = dict(name=b["name"], digest=b["digest"])
            r["phase"] = "accepted"
        else:
            r["phase"] = "rejected"
        self.persist()
        return [a, b]

    def close(self, reason):
        r = self.current
        require(
            r["phase"] in ("open", "frozen") and not any(t["status"] == "running" for t in r["trials"]),
            "当前阶段无法关闭",
        )
        r.update(phase="closed", reason=description(reason))
        self.persist()

    def restore(self, name, target):
        policy = self.find(name)
        target = Path(target).absolute()
        require(not target.resolve().is_relative_to(self.home), "不能写入框架状态目录")
        checked_copy(self.store / policy["digest"], target, policy["digest"])
        return policy

    def remember(self, rule):
        require(
            isinstance(rule, dict) and rule.keys() == {"trigger", "check", "boundary", "counterexample"},
            "经验需包含 trigger、check、boundary、counterexample",
        )
        self.state["notes"].append(
            dict(
                round=self.current["number"], created=utc(), **{k: description(v) for k, v in rule.items()}
            )
        )
        self.persist()

    def context(self):
        r = self.current
        require(r["phase"] == "open", "只在开发期提供提案上下文")
        best = leader(r) or r["trials"][0]
        evidence = []
        for t in r["trials"]:
            if t["kind"] == "proposal":
                continue
            info = dict(t)
            if t["status"] == "done":
                info["rows"] = self.rows(t)
            evidence.append(info)
        return dict(
            schema=1,
            round=r["number"],
            config=r["spec"]["config"],
            parent=best["name"],
            budget=budget(r),
            notes=self.state["notes"],
            dev=evidence,
        )

    def loop(self, steps):
        r = self.check("open")
        require("agent" in r["spec"], "请提供 agent/command.json 或由 Codex 直接提交 trial")
        require(steps >= 1, "steps 应为正数")
        self._allow(r, steps, steps)
        require(
            budget(r)["proposals"] + steps <= r["spec"]["config"]["budget"]["candidates"],
            "提案调用超出预算",
        )
        output = []
        for _ in range(steps):
            context = self.context()
            parent = self.find(context["parent"])
            with tempfile.TemporaryDirectory(prefix="hl-proposal-") as d:
                work = Path(d) / "candidate"
                t = self._reserve("proposal", parent)
                self.persist()
                started = time.monotonic()
                try:
                    meta = runner.propose(self.root, r["spec"], self.store, parent["digest"], context, work)
                    require(
                        isinstance(meta, dict) and meta.keys() == {"name", "hypothesis", "probe", "reject"},
                        "提案程序输出格式错误",
                    )
                    label(meta["name"])
                    for key in ("hypothesis", "probe", "reject"):
                        description(meta[key])
                    t.update(status="done", proposal=meta)
                except Exception as e:
                    t.update(status="error", error=str(e)[:1200])
                finally:
                    t.update(seconds=round(time.monotonic() - started, 5), finished=utc())
                    self.persist()
                if t["status"] == "error":
                    output.append(t)
                    break
                try:
                    trials = self.batch([dict(meta, parent=parent["name"])], generated=work)
                except (ValueError, OSError) as e:
                    t.update(status="error", error=str(e)[:1200])
                    self.persist()
                    output.append(t)
                    break
                output.extend(trials)
                if trials[0]["status"] == "error":
                    break
        return output
