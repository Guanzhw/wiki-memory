"""Offline cache/reader integrity and charging-boundary checks."""
import contextlib
import json
from pathlib import Path
import sqlite3
import shutil
import sys
import tempfile
import unittest
from unittest import mock

import replay
import run_eval as runner
import suite
from test_run_eval import FIXTURE, TinySuite


class ReplayTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.suite = TinySuite()
        self.writer = self.root / "writer.py"
        self.writer.write_text(FIXTURE)
        self.solver = self.root / "candidate.py"
        self.solver.write_text(FIXTURE.replace("work=Path(p['work_dir'])",
            "assert p['phase']=='solve'\nwork=Path(p['work_dir'])"))
        self.donor = self.root / "donor"
        self.out = self.root / "replay"
        self.donor_args = runner.parse(["--out", str(self.donor), "--adapter-id", "pinned-writer",
            "--adapter-json", json.dumps([sys.executable,str(self.writer),"normal"]), "--arms", "wiki"])
        self.args = replay.parse(["--donor", str(self.donor), "--out", str(self.out), "--same-writer-id",
            "pinned-writer", "--solver-id", "new-reader", "--adapter-json",
            json.dumps([sys.executable,str(self.solver),"normal"])])
        runner.execute(self.donor_args, self.suite)

    def test_only_solve_runs_with_source_snapshot_and_separate_accounting(self):
        old = runner.digest(self.donor / "ledger.sqlite3")
        report = replay.execute(self.args, self.suite)
        self.assertEqual(report["arms"]["wiki"]["counts"]["pass"], 1)
        self.assertEqual(report["new_ingest_calls"], 0)
        self.assertGreater(report["original_ingest_seconds"], 0)
        self.assertEqual([x["original_metrics"]["tool_calls"] for x in report["reused_ingestion"]], [2, 2])
        self.assertEqual(set(report["arms"]["wiki"]["phases"]), {"solve"})
        self.assertEqual(old,runner.digest(self.donor / "ledger.sqlite3"))
        with mock.patch.object(runner, "launch_adapter", side_effect=AssertionError("duplicated request")):
            self.assertEqual(report, replay.execute(self.args,self.suite))

    def test_writer_and_dataset_and_destination_invalidation(self):
        self.args.same_writer_id = "different-writer"
        with self.assertRaisesRegex(ValueError,"identity"):
            replay.execute(self.args,self.suite)
        self.args.same_writer_id = "pinned-writer"
        self.suite.revision = "updated metadata"
        with self.assertRaisesRegex(ValueError,"content"):
            replay.execute(self.args,self.suite)
        self.suite.revision = "locked-v1"
        self.writer.write_text(FIXTURE+"\n")
        with self.assertRaisesRegex(ValueError,"writer files"):
            replay.execute(self.args,self.suite)
        self.writer.write_text(FIXTURE)
        self.args.out = self.donor
        with self.assertRaisesRegex(ValueError,"distinct"):
            replay.execute(self.args,self.suite)

    def test_missing_donor_and_corrupt_destination_do_not_trigger_adapter(self):
        replay.execute(self.args,self.suite)
        with contextlib.closing(sqlite3.connect(self.out/"replay.sqlite3")) as db, db:
            db.execute("UPDATE stages SET snapshot=x'30' WHERE phase='ingest' AND ordinal=1")
        with mock.patch.object(runner,"launch_adapter",side_effect=AssertionError("unexpected request")):
            with self.assertRaisesRegex(ValueError,"replay cache differs"):
                replay.execute(self.args,self.suite)
            with contextlib.closing(sqlite3.connect(self.donor/"ledger.sqlite3")) as db, db:
                db.execute("DELETE FROM stages WHERE phase='ingest' AND ordinal=2")
            with self.assertRaisesRegex(ValueError,"missing or extra"):
                replay.execute(self.args,self.suite)

    def test_solver_change_on_resume_is_rejected(self):
        replay.execute(self.args,self.suite)
        self.solver.write_text(self.solver.read_text()+"\n")
        with self.assertRaisesRegex(ValueError,"binding differs"):
            replay.execute(self.args,self.suite)


class BundledSmokeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.adapter = self.root / "reader.py"
        self.adapter.write_text('''import json, sys
from pathlib import Path
p = json.load(sys.stdin)
assert p["phase"] == "solve" and p["arm"] == "wiki"
assert not any(term in str(p) for term in ["official_reason", "graded_with_suite", "handoff-smoke"])
assert not Path("session.txt").exists()
assert "atlas-feed.md" in Path(p["index"]).read_text()
assert (Path(p["memory_dir"]) / "atlas-feed.md").is_file()
(Path(p["work_dir"])/"push.py").write_text("def push(records,send): send(records)")
print(json.dumps({"status":"ok"}))
''')
        self.args = replay.parse(["--bundled-smoke", "--out", str(self.root / "run"),
            "--solver-id", "fixture-reader", "--adapter-json", json.dumps([sys.executable, str(self.adapter)])])

    def test_actual_source_single_fresh_solve_and_no_ingest_charge(self):
        with mock.patch.object(runner, "launch_adapter", wraps=runner.launch_adapter) as launch:
            report = replay.execute(self.args, suite)
            self.assertEqual(launch.call_count, 1)
            self.assertEqual(launch.call_args.args[1]["phase"], "solve")
        self.assertEqual(report["mode"], replay.FIXTURE_MODE)
        self.assertIsNone(report["donor"])
        self.assertIsNone(report["writer_id"])
        self.assertEqual(report["new_ingest_calls"], 0)
        self.assertEqual(report["original_ingest_seconds"], 163.574)
        self.assertEqual(len(report["reused_ingestion"]), 4)
        self.assertEqual(report["arms"]["wiki"]["counts"]["wrong"], 1)
        for record in report["reused_ingestion"]:
            self.assertIsNone(record["original_elapsed_seconds"])
            self.assertEqual(record["original_metrics"], {})
        self.assertIn("human-coordinated", report["published_development_fixture"]["original_build"]["method"])
        with mock.patch.object(runner, "launch_adapter", side_effect=AssertionError("duplicate solve")):
            self.assertEqual(report, replay.execute(self.args, suite))

    def test_changed_sources_are_rejected_before_dispatch(self):
        evidence = self.root / "copied"
        shutil.copytree(replay.EVIDENCE, evidence)
        with mock.patch.object(replay, "EVIDENCE", evidence), mock.patch.object(
                runner, "launch_adapter", side_effect=AssertionError("unexpected call")):
            with mock.patch.object(suite, "read_histories", return_value=["altered"]):
                with self.assertRaisesRegex(ValueError, "histories"):
                    replay.execute(self.args, suite)
            bad = evidence / "smoke-artifacts" / "wiki-write-4.zip"
            bad.write_bytes(bad.read_bytes() + b"x")
            with self.assertRaisesRegex(ValueError, "snapshot digest"):
                replay.execute(self.args, suite)
            mf = evidence / "handoff-smoke.json"
            mf.write_text(mf.read_text() + " ")
            with self.assertRaisesRegex(ValueError, "manifest digest"):
                replay.execute(self.args, suite)

    def test_no_production_writer_or_alternate_arm_claim(self):
        self.args.same_writer_id = "my-production-writer"
        with self.assertRaisesRegex(ValueError,"wiki reader-only"):
            replay.execute(self.args,suite)
        self.args.same_writer_id = None
        self.args.arm = "raw"
        with self.assertRaisesRegex(ValueError,"wiki reader-only"):
            replay.execute(self.args,suite)


if __name__ == "__main__":
    unittest.main()
