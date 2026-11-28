"""Offline subprocess tests for the evaluation runner; no provider clients."""
import contextlib
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

import run_eval as runner


class TinySuite:
    def __init__(self):
        self.revision = "locked-v1"
        self.case = {"id": "grader_canary", "prompt": "Compute the current total; deliver answer.txt",
                     "artifact": "answer.txt", "oracle": "hidden-key", "checker": "secret-checker.py"}

    def load_cases(self, split):
        return [self.case]

    def case_fingerprint(self, case):
        return self.revision

    def read_histories(self, case):
        return ["rule A", "rule B"]

    def stage_task(self, case, work):
        (work / "visible.txt").write_text("3 records")

    def grade_task(self, case, work):
        return (work / "answer.txt").read_text() == "6"


FIXTURE = """
import json
from pathlib import Path
import sys
p=json.load(sys.stdin)
work=Path(p['work_dir'])
memory=Path(p['memory_dir'])
mode=sys.argv[1]
assert all(label not in str(p) and label not in str(Path.cwd()) for label in ('grader_canary','secret-checker','hidden-key'))
assert not (Path.cwd()/'previous_process').exists()
(Path.cwd()/'previous_process').touch()
assert 'TEST_HOST_CREDENTIAL' not in __import__('os').environ
if mode=='error':
    raise SystemExit(9)
if p['phase']=='ingest':
    assert 'current total' not in p['prompt'] and not list(work.iterdir())
    text=Path(p['history_file']).read_text()
    if text=='rule A':
        assert list(memory.iterdir()) == [memory/'INDEX.md']
        assert Path(p['index']).read_text()=='# Project INDEX\\n'
    else:
        assert (memory/'INDEX.md').read_text()=='# Project INDEX\\nrule A'
    with (memory/'INDEX.md').open('a') as f: f.write(text)
else:
    assert 'rule A' not in str(p) and 'rule B' not in str(p)
    assert 'history_file' not in p and not Path('session.txt').exists()
    assert (work/'visible.txt').read_text()=='3 records'
    if p['arm']=='raw':
        assert (memory/'session-001.txt').read_text()=='rule A'
        assert (memory/'session-002.txt').read_text()=='rule B'
        assert Path(p['index']).read_text()=='session-001.txt\\nsession-002.txt\\n'
    if p['arm']=='wiki':
        assert Path(p['index']).read_text()=='# Project INDEX\\nrule Arule B'
    if p['arm']=='none':
        assert not list(memory.iterdir())
    if mode!='missing':
        (work/'answer.txt').write_text('wrong' if p['arm']=='none' else '6')
    if mode=='symlink':
        (work/'unexpected').symlink_to(sys.executable)
print(json.dumps({'status':'ok','metrics':{'tool_calls': 2}}))
"""


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.adapter = self.root / "fixture.py"
        self.adapter.write_text(FIXTURE)
        self.suite = TinySuite()

    def args(self, mode="normal"):
        cmd = json.dumps([sys.executable, str(self.adapter), mode])
        return runner.parse(["--out", str(self.root/"run"), "--adapter-id", "fixture-v1",
                             "--adapter-json", cmd])

    @contextlib.contextmanager
    def ledger(self):
        with contextlib.closing(sqlite3.connect(self.root/"run"/"ledger.sqlite3")) as db:
            yield db

    def test_paired_freshness_visibility_and_exact_resume(self):
        args = self.args()
        with mock.patch.dict("os.environ", {"TEST_HOST_CREDENTIAL": "never-deliver"}):
            report = runner.execute(args, self.suite)
        self.assertEqual(report["arms"]["none"]["counts"]["wrong"], 1)
        self.assertEqual(report["paired"]["raw_vs_wiki"]["both_pass"], 1)
        self.assertEqual(report["paired"]["none_vs_wiki"]["right_only_pass"], 1)
        self.assertEqual(report["arms"]["wiki"]["phases"]["ingest"]["stages"], 2)
        self.assertIsNone(report["arms"]["wiki"]["phases"]["solve"]["metrics"]["input_tokens"]["total"])
        self.assertEqual(report["arms"]["raw"]["phases"]["ingest"]["metrics"]["input_tokens"]["total"], 0)
        with mock.patch.object(runner, "launch_adapter", side_effect=AssertionError("replay")):
            self.assertEqual(report, runner.execute(args, self.suite))

    def test_refuses_changed_binding(self):
        args = self.args()
        runner.execute(args, self.suite)
        self.suite.revision = "new"
        with self.assertRaisesRegex(ValueError, "differs"):
            runner.execute(args, self.suite)
        self.suite.revision = "locked-v1"
        self.adapter.write_text(FIXTURE + "\n")
        with self.assertRaisesRegex(ValueError, "differs"):
            runner.execute(args, self.suite)

    def test_ambiguous_exit_is_not_replayed_and_others_dispatched(self):
        args = self.args()
        args.arms = ["wiki", "raw"]
        original = runner.launch_adapter
        def interrupt(argv, request, cwd, env):
            if request["phase"]=="ingest" and (cwd/"session.txt").read_text()=="rule B":
                raise KeyboardInterrupt()
            return original(argv, request, cwd, env)
        with mock.patch.object(runner, "launch_adapter", interrupt):
            with self.assertRaises(KeyboardInterrupt):
                runner.execute(args, self.suite)
        interrupted = json.loads((args.out/"summary.json").read_text())
        self.assertFalse(interrupted["all_arms_rankable"])
        self.assertEqual(interrupted["arms"]["wiki"]["counts"]["unresolved"],1)
        with self.ledger() as db:
            self.assertEqual(db.execute("SELECT phase,ordinal,status FROM stages ORDER BY ordinal").fetchall(),
                             [("ingest",1,"ok"),("ingest",2,"in_flight")])
        def forbid_wiki(argv, request, cwd, env):
            self.assertNotEqual(request["arm"], "wiki")
            return original(argv, request, cwd, env)
        with mock.patch.object(runner, "launch_adapter", forbid_wiki):
            report = runner.execute(args, self.suite)
        self.assertEqual(report["arms"]["wiki"]["counts"]["unresolved"],1)
        self.assertEqual(report["arms"]["raw"]["counts"]["pass"],1)
        self.assertEqual(report["paired"]["wiki_vs_raw"]["unpaired"],1)

    def test_completed_remote_solve_can_be_graded_after_interruption(self):
        args = self.args()
        args.arms = ["none"]
        with mock.patch.object(self.suite,"grade_task",side_effect=KeyboardInterrupt()):
            with self.assertRaises(KeyboardInterrupt):
                runner.execute(args,self.suite)
        with mock.patch.object(runner,"launch_adapter",side_effect=AssertionError("replay")):
            self.assertEqual(runner.execute(args,self.suite)["arms"]["none"]["counts"]["wrong"],1)

    def test_missing_error_and_wrong_do_not_collapse(self):
        for mode, status in (("missing","missing"),("error","error"),("symlink","error")):
            with self.subTest(mode=mode):
                args = self.args(mode)
                args.out = self.root/mode
                args.arms = ["none"]
                arm = runner.execute(args,self.suite)["arms"]["none"]
                self.assertEqual(arm["counts"][status], 1)
                self.assertEqual(arm["graded"], 0)
                self.assertIsNone(arm["pass_rate_graded"])
                self.assertEqual(arm["passes_per_assigned"],0)
                self.assertFalse(arm["rankable"])

    def test_official_grader_reason_survives_only_on_host(self):
        args = self.args()
        args.arms = ["none"]
        with mock.patch.object(self.suite, "grade_detail", create=True, return_value=(False, "private grader oracle detail")):
            result = runner.execute(args,self.suite)
        self.assertEqual(result["tasks"][0]["detail"], "private grader oracle detail")
        with self.ledger() as db:
            self.assertNotIn("oracle detail", db.execute("SELECT request FROM stages").fetchone()[0])
        self.assertTrue(result["all_arms_rankable"])

    def test_grader_fault_is_not_a_miss(self):
        args = self.args()
        args.arms = ["none"]
        with mock.patch.object(self.suite, "grade_task", side_effect=RuntimeError("grader unavailable")):
            result = runner.execute(args,self.suite)
        self.assertEqual(result["arms"]["none"]["counts"]["grader_error"],1)


if __name__ == "__main__":
    unittest.main()
