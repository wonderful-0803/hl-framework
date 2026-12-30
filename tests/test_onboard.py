"""Real local onboarding exercises without project data or network."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from hl.__main__ import init, parser, run
from hl.engine import Experiment
from hl.io import Invalid, read, write

PROPOSAL = dict(name="clamp", hypothesis="阻止超额领取", probe="库存小于需求", reject="已可履约的订单退化")
OLD = "def allocate(stock, request):\n    return request\n"
NEW = "def allocate(stock, request):\n    return min(stock, request)\n"


def cli(*args):
    return run(parser().parse_args([str(a) for a in args]))


class Onboarding(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.repo = self.base / "new project"
        self.repo.mkdir()
        self.lab = self.repo / ".hl-lab" / "orders"
        self.plan = self.base / "spec.json"
        self.code = self.repo / "stock.py"
        self.code.write_text(OLD)
        (self.repo / "test_stock.py").write_text(
            "from stock import allocate as f\nassert f(2, 1) == 1\nassert f(1, 1) == 1\n"
        )
        self.spec = dict(
            name="orders",
            goal="限量发货",
            why="每次发货都需判断可用量",
            oracle="规则和已有断言",
            sources=["stock.py"],
            entry=dict(kind="python", path="stock.py", symbol="allocate"),
            tests=["test_stock.py"],
            checks=[["{python}", "-B", "test_stock.py"]],
            dev=dict(assertions=["test_stock.py"], extra=[dict(input=[2, 3], expected=2)]),
            gate=[dict(input=[6, 11], expected=6, id="unseen-case")],
        )

    def start(self, expected=0, *args):
        write(self.plan, self.spec)
        result, code = cli("--json", "onboard", self.repo, "--plan", self.plan, *args)
        self.assertEqual(code, expected, result["baseline"].get("error"))
        return result

    def candidate(self, body=NEW):
        path = self.lab / "candidates" / PROPOSAL["name"]
        cli("-p", self.lab, "restore", "stable", path)
        (path / "stock.py").write_text(body)
        write(self.lab / "proposals.json", [PROPOSAL])

    def finish(self):
        return cli("-p", self.lab, "--json", "first", "--plan", "proposals.json")

    def test_scan_has_no_side_effects_or_imports(self):
        self.code.write_text("open('oops','w')\nraise RuntimeError()\n" + OLD)
        for name in [".env.py", "secrets.py", "private/stock.py", "holdout/x.py", "node_modules/t.py"]:
            p = self.repo / name
            p.parent.mkdir(exist_ok=True)
            p.write_text(NEW)
        (self.repo / "mirror.py").symlink_to(self.code)
        (self.repo / "do_not_follow").symlink_to(self.base)
        (self.repo / "dispatch.ts").write_text("export const rankItems = (x: number[]) => x")
        before = list(self.repo.rglob("*"))
        info, rc = cli("scan", self.repo)
        self.assertEqual((rc, info["state"], info["source_count"]), (0, "review", 2))
        self.assertEqual(info["candidates"][0]["related_tests"], ["test_stock.py"])
        self.assertEqual({c["symbol"] for c in info["candidates"]}, {"allocate", "rankItems"})
        self.assertEqual(cli("onboard", self.repo)[0], info)
        self.assertEqual(before, list(self.repo.rglob("*")))

    def test_start_candidate_first_resume_and_drift(self):
        result = self.start()
        self.assertFalse(result["resumed"])
        self.assertEqual(cli("scan", self.repo)[0]["source_status"][".hl-lab/orders"], "match")
        self.assertEqual(result["baseline"]["result"]["n"], 3)
        self.assertEqual(result["baseline"]["result"]["totals"]["correct"], 2)
        self.assertEqual(cli("scan", self.repo)[0]["experiments"], [".hl-lab/orders"])
        context = cli("-p", self.lab, "context")[0]
        self.assertNotIn("unseen-case", str(context))
        self.assertIn("expected", str(context))
        self.candidate()
        outcome, code = self.finish()
        self.assertEqual((code, outcome["status"]["phase"]), (0, "accepted"))
        self.assertEqual(outcome["audit"]["verified"], 5)
        self.assertNotIn("unseen-case", Path(outcome["report"]).read_text())
        self.assertTrue(self.start()["resumed"])
        self.assertEqual(self.finish()[0]["audit"], outcome["audit"])
        self.assertEqual(self.code.read_text(), OLD)
        self.code.write_text(NEW)
        self.assertEqual(cli("scan", self.repo)[0]["source_status"][".hl-lab/orders"], "changed")
        with self.assertRaises(Invalid):
            self.start()
        self.assertEqual((self.lab / "baseline/stock.py").read_text(), OLD)

    def test_development_only_records_a_gain_without_changing_stable(self):
        self.spec.pop("gate")
        self.assertTrue(self.start()["dev_only"])
        with self.assertRaisesRegex(Invalid, "尚未试验"):
            cli("-p", self.lab, "first")
        self.candidate()
        j = Experiment(self.lab)
        j.batch([PROPOSAL])
        with self.assertRaisesRegex(Invalid, "未提供独立验收数据"):
            j.freeze()
        result, code = cli("-p", self.lab, "first")
        self.assertEqual((code, result["status"]["phase"]), (0, "closed"))
        self.assertEqual(result["status"]["leader"], "clamp")
        self.assertEqual(result["audit"]["verified"], 3)
        self.assertIn("开发证据", result["reason"])
        self.assertEqual(result["status"]["stable"]["name"], "base")
        self.assertFalse(Experiment(self.lab).current["consumed"])

    def test_first_reuses_an_existing_replay(self):
        self.start()
        self.candidate()
        j = Experiment(self.lab)
        j.batch([PROPOSAL])
        j.replay("clamp")
        result, rc = cli("-p", self.lab, "first")
        self.assertEqual((rc, result["audit"]["verified"]), (0, 5))
        self.assertEqual(len([r for r in result["scores"] if r["kind"] == "replay"]), 1)

    def test_no_gain_saves_holdout(self):
        self.start()
        self.candidate(OLD.replace("return request", "return max(0, request)"))
        result, code = self.finish()
        self.assertEqual((code, result["status"]["phase"]), (0, "closed"))
        self.assertEqual(result["audit"]["verified"], 2)
        self.assertFalse(Experiment(self.lab).current["consumed"])

    def test_holdout_tie_rejected_only_once(self):
        self.spec["gate"] = [dict(input=[7, 4], expected=4)]
        self.start()
        self.candidate()
        result, code = self.finish()
        self.assertEqual((code, result["status"]["phase"]), (3, "rejected"))
        self.assertEqual(result["status"]["stable"]["name"], "base")
        self.assertEqual(result, self.finish()[0])

    def test_nonzero_regression_command_is_an_error(self):
        self.start()
        self.candidate("def allocate(stock, request):\n    return 2\n")
        with self.assertRaisesRegex(Invalid, "均未完成"):
            self.finish()
        j = Experiment(self.lab)
        self.assertIn("AssertionError", j.current["trials"][-1]["error"])
        self.assertFalse(j.current["consumed"])

    def test_disallow_ambiguous_inputs_and_unsupported_plans(self):
        for patch in [
            dict(gate=[dict(input=[1.0, 1.0], expected=1)]),
            dict(oracle=""),
            dict(dev=[]),
            dict(dev=dict(assertions=["stock.py"])),
            dict(typo=True),
            dict(entry=None),
            dict(checks=[]),
            dict(support=["stock.py"]),
            dict(sources=["../spec.json"]),
        ]:
            with self.subTest(patch=patch), self.assertRaises(Invalid):
                write(self.plan, {**self.spec, **patch})
                cli("onboard", self.repo, "--plan", self.plan)
        self.assertFalse(self.lab.exists())

    def test_no_overwrite_and_no_symlink(self):
        link = self.repo / "code.py"
        link.symlink_to(self.code)
        (self.repo / ".env").write_text("test")
        for x in [link.name, ".env"]:
            self.spec["support"] = [x]
            with self.assertRaises(Invalid):
                self.start()
        self.spec.pop("support")
        self.lab.mkdir(parents=True)
        with self.assertRaises(Invalid):
            self.start()
        self.assertFalse(list(self.lab.iterdir()))

    @unittest.skipUnless(shutil.which("node"), "requires Node.js")
    def test_javascript_module_and_file_inputs(self):
        (self.repo / "sort.mjs").write_text("export async function rank(a){return a.slice().sort()}")
        write(self.base / "visible.json", [dict(input=[["b", "a"]], expected=["a", "b"])])
        self.spec.update(
            sources=["sort.mjs"],
            entry=dict(kind="node", path="sort.mjs", symbol="rank"),
            tests=[],
            checks=[],
            dev={"file": "visible.json"},
            gate=None,
        )
        self.assertEqual(self.start()["baseline"]["result"]["totals"]["correct"], 1)

    def test_command_entry_json_false_is_distinct_from_zero(self):
        (self.repo / "run.py").write_text("import json,sys\nprint(json.dumps(json.load(sys.stdin)))")
        self.spec.update(
            sources=["run.py"],
            entry=dict(kind="command", argv=["{python}", "-I", "run.py"]),
            dev=[dict(input=None, expected=None), dict(input=False, expected=0)],
            checks=[],
            tests=[],
            gate=None,
        )
        self.assertEqual(self.start()["baseline"]["result"]["totals"]["correct"], 1)

    def test_custom_judge_preserves_existing_protocol(self):
        adapter = self.base / "adapter"
        init(adapter, "starter")
        cfg = read(adapter / "hl.json")
        cfg.update(name="orders", goal="限量发货")
        write(adapter / "hl.json", cfg)
        shutil.copy2(adapter / "baseline/lookup.py", self.repo / "lookup.py")
        self.spec = dict(
            name="orders",
            goal="限量发货",
            why="示例",
            oracle="原生评测",
            sources=["lookup.py"],
            native="adapter",
        )
        result = self.start(0, "--out", self.base / "external")
        self.assertEqual(result["status"]["phase"], "open")
        self.assertFalse(self.lab.exists())
