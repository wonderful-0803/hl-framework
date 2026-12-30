from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from hl.__main__ import init
from hl.engine import Experiment
from hl.io import Invalid, digest_tree, lock, parse, read, write
from hl.model import budget
from hl.protocol import compare, normalize, validate

PLAN = dict(name="unique", hypothesis="折叠大小写。", probe="NoDe", reject="精确匹配退化。")


class Project(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.root = self.folder / "work"
        init(self.root, "starter")
        self.cfg = read(self.root / "hl.json")
        self.j = Experiment(self.root)
        self.home = self.j.home

    def refresh(self):
        self.j = Experiment(self.root)
        return self.j

    def add(self, name, body):
        p = self.root / "candidates" / name / "lookup.py"
        p.parent.mkdir()
        p.write_text(body)
        return dict(PLAN, name=name)

    def decision(self):
        self.j.start()
        first = self.j.batch([PLAN])[0]
        self.assertEqual(first["result"]["verdict"], "better")
        self.j.freeze()
        return first

    def test_lifecycle_and_frozen_snapshot(self):
        first = self.decision()
        source = self.root / "candidates/unique"
        original = digest_tree(source)
        (source / "lookup.py").write_text("raise RuntimeError()")
        with self.assertRaises(Invalid):
            self.j.batch([PLAN])
        self.refresh().accept()
        self.assertEqual(self.j.current["phase"], "accepted")
        self.assertEqual(self.refresh().audit()["stable"]["name"], first["name"])
        self.j.restore("stable", self.folder / "out")
        self.assertEqual(digest_tree(self.folder / "out"), original)
        self.assertNotEqual(digest_tree(self.root / "baseline"), original)
        with self.assertRaises(Invalid):
            self.j.restore("stable", self.folder / "out")
        with self.assertRaises(Invalid):
            self.j.accept()
        with self.assertRaises(Invalid):
            self.j.start()
        self.assertNotIn("evidence", self.j.rows(self.j.current["trials"][-1])[0])
        self.assertNotIn("action", self.j.rows(self.j.current["trials"][-1])[0])
        with self.assertRaises(Invalid):
            self.j.context()

    def test_round_inherits_winner(self):
        self.decision()
        self.j.accept()
        write(
            self.root / "data/more/manifest.json",
            dict(dataset="test-next", count=1, samples=[["new", "Ban", ["ban"], "ban"]]),
        )
        first = self.refresh().start("more")[0]
        self.assertEqual(first["name"], "unique")
        self.assertEqual(first["digest"], self.j.state["stable"]["digest"])
        self.assertEqual(self.j.audit()["rounds"], 2)

    def test_failed_acceptance_does_not_promote(self):
        # A deliberately overfitted candidate. It cannot generalize to new data.
        bad = self.add(
            "limited",
            """import json,sys
k,x=json.load(sys.stdin)
print(json.dumps(k if k in x else "node" if k.lower()=="node" else None))
""",
        )
        self.j.start()
        self.j.batch([bad])
        self.j.freeze()
        self.j.accept()
        self.assertEqual(self.j.current["phase"], "rejected")
        self.assertEqual(self.refresh().audit()["stable"]["name"], "base")
        with self.assertRaises(Invalid):
            self.j.start()

    def test_invalid_gate_charged_and_spent(self):
        p = self.root / "data/gate/manifest.json"
        data = read(p)
        data["count"] += 1
        write(p, data)
        self.decision()
        self.j.accept()
        self.assertEqual(self.j.current["phase"], "inconclusive")
        self.assertEqual(self.j.audit()["stable"]["name"], "base")
        with self.assertRaises(Invalid):
            self.j.start()

    def test_parallel_distinct_outputs_and_provenance(self):
        second = self.add("no_result", "print('null')")
        self.j.start()
        a, b = self.j.batch([PLAN, second], 2)
        self.assertEqual(a["result"]["verdict"], "better")
        self.assertEqual(b["result"]["verdict"], "blocked")
        self.assertEqual(a["reference"], b["reference"])
        self.assertNotEqual(a["proof"], b["proof"])
        self.assertEqual(self.refresh().audit()["verified"], 3)
        self.assertNotIn("lookup-check", json.dumps(self.j.context()))
        with self.assertRaises(Invalid):
            self.j.freeze("no_result")

    def test_replay_is_charged_not_another_candidate(self):
        self.j.start()
        self.j.batch([PLAN])
        self.j.replay("unique")
        self.assertEqual(budget(self.j.current)["candidates"], 1)
        self.assertEqual(budget(self.j.current)["calls"], 3)
        self.j.freeze()

    def test_timeout_and_failed_trials_count(self):
        self.cfg["budget"].update(timeout_s=1, candidates=2, calls=5)
        write(self.root / "hl.json", self.cfg)
        p = self.add("slow", "import time\ntime.sleep(6)")
        f = self.add("error", "raise RuntimeError('bad code')")
        self.j.start()
        a, b = self.j.batch([p, f], jobs=2)
        self.assertIn("超时", a["error"])
        self.assertEqual(b["status"], "error")
        self.assertEqual(budget(self.j.current)["remaining_candidates"], 0)
        with self.assertRaises(Invalid):
            self.j.batch([PLAN])
        with self.assertRaises(Invalid):
            self.j.replay("stable")
        self.assertEqual(self.j.audit()["verified"], 1)
        self.assertEqual(self.j.audit()["errors"], 2)

    def test_drift_and_tamper_fail_closed(self):
        self.j.start()
        data = self.root / "data/dev/manifest.json"
        original = data.read_bytes()
        data.write_bytes(original + b" ")
        with self.assertRaises(Invalid):
            self.j.batch([PLAN])
        data.write_bytes(original)
        t = self.j.batch([PLAN])[0]
        evidence = self.home / "runs" / (t["id"] + ".json")
        write(evidence, dict(rows=[]))
        with self.assertRaises(Invalid):
            self.j.audit()
        with self.assertRaises(Invalid):
            self.j.freeze()

    def test_malformed_and_missing_rows(self):
        for val in ['{"key":1,"key":1}', "[NaN]", "[-Infinity]"]:
            with self.assertRaises(Invalid):
                parse(val)
        row = dict(id="1", metrics={"correct": 1}, ok=True)
        for records in [
            [],
            [row, row],
            [dict(row, ok=1), row],
            [row, dict(row, id="2", metrics={"correct": float("inf")})],
        ]:
            with self.assertRaises(Invalid):
                normalize(dict(schema=1, rows=records), self.cfg, 2)
        with self.assertRaises(Invalid):
            compare([dict(row, group="a")], [dict(row, group="b")], self.cfg)

    def test_guards_beat_aggregate(self):
        def item(k, x):
            return dict(id=k, group="all", ok=True, metrics=dict(correct=x))

        verdict = compare([item("a", 1), item("b", 0)], [item("a", 0), item("b", 2)], self.cfg)
        self.assertEqual(verdict["verdict"], "blocked")
        self.assertEqual(verdict["gain"], 1)

    def test_threshold_and_tie_breaker(self):
        self.cfg.update(min_gain=2, tie=dict(key="work", direction="min"))
        validate(self.cfg)

        def item(x, y):
            return [dict(id="x", group="test", ok=True, metrics=dict(correct=x, work=y))]

        self.assertEqual(compare(item(0, 2), item(1, 1), self.cfg)["verdict"], "insufficient")
        self.assertEqual(compare(item(0, 2), item(0, 1), self.cfg)["verdict"], "simpler")

    def test_lock_and_symlink_escape(self):
        with lock(self.home):
            with self.assertRaises(Invalid), lock(self.home):
                pass
        self.j.start()
        (self.root / "candidates/unique/bad").symlink_to(self.root / "hl.json")
        with self.assertRaises(Invalid):
            self.j.batch([PLAN])
        with self.assertRaises(Invalid):
            self.j.batch([dict(PLAN, source="../other")])
        with self.assertRaises(Invalid):
            self.j.batch([dict(PLAN, source="judge")])

    def test_integrity_on_reopen(self):
        self.j.start()
        state = read(self.j.path)
        state["state"]["stable"]["name"] = "forged"
        write(self.j.path, state)
        with self.assertRaises(Invalid):
            self.refresh()

    def test_modified_stored_policy_detected(self):
        trial = self.decision()
        (self.j.store / trial["digest"] / "lookup.py").write_text("print(42)")
        with self.assertRaises(Invalid):
            self.j.accept()

    def test_interrupted_execution_cannot_silently_retry(self):
        self.j.start()
        self.j._reserve("replay", self.j.find("stable"), self.j.current["trials"][0])
        self.j.persist()
        with self.assertRaises(Invalid):
            self.refresh().batch([PLAN])
        self.j.recover()
        self.assertEqual(budget(self.j.current)["calls"], 2)
        self.assertEqual(self.j.current["trials"][-1]["status"], "error")

    def test_agent_takes_feedback(self):
        root = self.folder / "other"
        init(root, "cache")
        j = Experiment(root)
        j.start()
        out = j.loop(steps=3)
        self.assertEqual(len(out), 3)
        self.assertEqual(out[0]["result"]["verdict"], "blocked")
        self.assertTrue(out[-1]["name"].endswith("compact"))
        self.assertEqual(out[-1]["parent"], out[1]["name"])
        self.assertEqual(budget(j.current)["proposals"], 3)
        j.freeze()
        self.assertEqual(j.audit()["verified"], 4)

    def test_renamed_dataset_remains_spent(self):
        self.decision()
        self.j.accept()
        manifest = read(self.root / "data/gate/manifest.json")
        manifest.update(dataset="different-label")
        write(self.root / "data/alias/manifest.json", manifest)
        with self.assertRaises(Invalid):
            self.j.start("alias")

    def test_illegal_mutation_of_policy(self):
        self.j.start()
        bad = self.add(
            "overwrite",
            "from pathlib import Path\nPath('leak.txt').write_text('changed')\nprint('null')",
        )
        trial = self.j.batch([bad])[0]
        self.assertEqual(trial["status"], "error")
        self.assertIn("改写", trial["error"])
        self.assertFalse((self.root / "candidates/overwrite/leak.txt").exists())

    def test_recovery_during_heldout(self):
        self.decision()
        r = self.j.current
        a = self.j._reserve("gate-base", self.j.state["stable"])
        self.j._reserve("gate-choice", self.j.find("unique"), a)
        r.update(consumed=True, phase="testing")
        self.j.persist()
        self.refresh().recover()
        self.assertEqual(self.j.current["phase"], "inconclusive")
        self.assertEqual(self.j.audit()["stable"]["name"], "base")
        with self.assertRaises(Invalid):
            self.j.start()

    def test_migration_note_does_not_carry_evidence(self):
        import contextlib
        import io
        from unittest.mock import patch

        from hl.__main__ import main

        self.j.start()
        rule = dict(trigger="x", check="y", boundary="z", counterexample="w")
        self.j.remember(rule)
        filename = self.folder / "note.json"
        with (
            patch("sys.argv", ["hl", "-p", str(self.root), "export-note", "1", str(filename)]),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(main(), 0)
        self.assertEqual(read(filename), rule)

    def test_no_promotion_when_inconclusive(self):
        self.j.start()
        p = self.add(
            "same",
            (self.root / "baseline/lookup.py").read_text() + "\n# documentation only\n",
        )
        trial = self.j.batch([p])[0]
        self.assertEqual(trial["result"]["verdict"], "unchanged")
        with self.assertRaises(Invalid):
            self.j.freeze()
        self.j.close("预算保留到下一轮")
        self.assertEqual(self.j.audit()["stable"]["name"], "base")

    def test_proposal_and_report_output_are_separate(self):
        from hl.view import html

        self.j.start()
        self.j.remember(
            dict(trigger="</script><script>test()", check="X", boundary="Y", counterexample="Z")
        )
        report = html(self.j)
        self.assertNotIn("</script><script>test()", report)
        self.assertNotIn("/*DATA*/", report)


if __name__ == "__main__":
    unittest.main()
