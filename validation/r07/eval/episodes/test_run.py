import contextlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from episodes import run


class Scenario:
    __file__ = __file__

    def __init__(self):
        self.revision = "one"
        self.feedback_calls = []

    def build(self, split):
        return [
            {"kind":"observe", "id":"private-source-id", "text":"public hello " + split},
            {"kind":"act", "id":"private-probe-id", "prompt":"initial task",
             "inputs":{"first.txt":self.revision}},
            {"kind":"observe", "id":"private-later-source", "text":"later-marker"},
            {"kind":"act", "id":"final", "prompt":"final task",
             "inputs":{"next.txt":"current public data"}},
            {"kind":"observe", "id":"ignored", "text":"terminal-source"},
        ]

    def grade(self, event_id, answer, split):
        if not isinstance(answer,dict):
            return False, "secret rubric"
        return (event_id == "final" and answer.get("ok") is True), "secret rubric"

    def feedback(self, event_id, answer, split):
        assert event_id == "private-probe-id"
        self.feedback_calls.append((event_id,answer))
        return "observed actual " + str(answer["choice"])


ADAPTER = """
import json
from pathlib import Path
import sys
req=json.load(sys.stdin)
memory=Path('memory')
work=Path('work')
history=''.join(p.read_text() for p in sorted(memory.glob('*')) if p.is_file())
packet=str(req) + history
mode=sys.argv[1]
assert all(private not in packet for private in ['private-probe-id','private-source-id','secret rubric','private-later-source'])
assert not Path('was-here').exists()
Path('was-here').touch()
if req['phase']=='ingest':
    assert not list(work.iterdir())
    observed=Path('session.txt').read_text()
    assert 'secret rubric' not in observed and 'terminal-source' not in observed
    with (memory/'INDEX.md').open('a') as f: f.write(observed+'\\n')
else:
    assert not Path('session.txt').exists()
    if 'initial task' in req['prompt']:
        assert 'later-marker' not in packet and not (work/'next.txt').exists()
        assert (work/'first.txt').read_text() in ('one','two')
        option={'none':'empty','wiki':'index','raw':'archive'}[req['arm']]
        if mode=='bad':
            (work/'answer.json').write_text('{"choice":1,"choice":2}')
        elif mode!='missing':
            (work/'answer.json').write_text(json.dumps({'choice':option}))
    else:
        assert 'final task' in req['prompt'] and not (work/'first.txt').exists()
        assert (work/'next.txt').is_file()
        if req['arm']=='none':
            assert not history
        else:
            assert 'later-marker' in history and 'public hello' in history
            if mode not in ('bad','missing'):
                expected = 'archive' if req['arm']=='raw' else 'index'
                other = 'index' if req['arm']=='raw' else 'archive'
                assert 'observed actual '+expected in history and 'observed actual '+other not in history
            else:
                assert 'observed actual' not in history
        (work/'answer.json').write_text(json.dumps({'ok':req['arm']!='none'}))
print(json.dumps({'status':'ok','metrics':{'tool_calls':1}}))
"""


class TrajectoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.adapter = self.root/"adapter.py"
        self.adapter.write_text(ADAPTER)
        self.module = Scenario()

    def args(self,mode="normal",extra=()):
        return run.parse(["--out",str(self.root/mode),"--scenario","continuous","--adapter-id","fixture",
                          "--adapter-json",json.dumps([sys.executable,str(self.adapter),mode]),*extra])

    def execute(self,args):
        return run.execute(args,{"continuous":self.module})

    def test_trajectory_isolation_costs_feedback_and_resume(self):
        args=self.args()
        r=self.execute(args)
        self.assertTrue(r["all_arms_rankable"])
        self.assertEqual(r["arms"]["wiki"]["counts"],{"wrong":1,"pass":1})
        self.assertEqual(r["paired"]["none_vs_wiki"]["right_only_pass"],1)
        self.assertEqual(r["arms"]["wiki"]["cost"]["write"]["adapter_completed"],3)
        final=next(a for a in r["actions"] if a["event"]=="final" and a["arm"]=="wiki")
        self.assertEqual(final["cost"]["write"]["stages"],2)
        self.assertEqual(final["cumulative_cost"]["write"]["stages"],3)
        self.assertEqual(final["cumulative_cost"]["act"]["stages"],2)
        with contextlib.closing(sqlite3.connect(args.out/"ledger.sqlite3")) as db:
            dates=db.execute("SELECT o.graded_at,p.recorded_at FROM outcomes o JOIN public_posts p USING(project,arm,pos)").fetchall()
            self.assertEqual(len(dates),3)
            self.assertTrue(all(first<=second for first,second in dates))
            self.assertEqual(db.execute("SELECT count(*) FROM stages WHERE ordinal>=4 AND phase='ingest'").fetchone()[0],0)
        calls=list(self.module.feedback_calls)
        with mock.patch.object(run.v1,"launch_adapter",side_effect=AssertionError("duplicate")):
            self.assertEqual(self.execute(args),r)
        self.assertEqual(self.module.feedback_calls,calls)
        self.module.revision="two"
        with self.assertRaisesRegex(ValueError,"changed"):
            self.execute(args)

    def test_missing_and_ambiguous_submissions_continue_without_feedback(self):
        for mode,status in (("missing","missing"),("bad","malformed")):
            with self.subTest(mode=mode):
                r=self.execute(self.args(mode))
                self.assertFalse(r["all_arms_rankable"])
                self.assertEqual(r["arms"]["wiki"]["counts"],{status:1,"pass":1})
                self.assertEqual(r["arms"]["wiki"]["cost"]["write"]["stages"],2)
                self.assertEqual(self.module.feedback_calls,[])

    def test_unknown_writer_outcome_prevents_replay_and_preserves_prior_score(self):
        args=self.args(extra=("--arms","wiki","raw"))
        original=run.v1.launch_adapter
        def interrupt(argv,req,cwd,env):
            if req["phase"]=="ingest" and "own_submission" in (cwd/"session.txt").read_text():
                raise KeyboardInterrupt()
            return original(argv,req,cwd,env)
        with mock.patch.object(run.v1,"launch_adapter",interrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.execute(args)
        def forbid_wiki(argv,req,cwd,env):
            self.assertNotEqual(req["arm"],"wiki")
            return original(argv,req,cwd,env)
        with mock.patch.object(run.v1,"launch_adapter",forbid_wiki):
            r=self.execute(args)
        self.assertEqual(r["arms"]["wiki"]["counts"],{"wrong":1,"unresolved":1})
        self.assertEqual(r["arms"]["raw"]["counts"],{"wrong":1,"pass":1})

    def test_prefix_excludes_later_sources_and_is_bound_on_resume(self):
        args=self.args(extra=("--through","private-probe-id"))
        r=self.execute(args)
        self.assertEqual(r["through"],"private-probe-id")
        self.assertEqual(r["arms"]["raw"]["assigned"],1)
        self.assertEqual(r["arms"]["raw"]["cost"]["write"]["stages"],1)
        self.assertEqual(self.module.feedback_calls,[])
        args.through=None
        with self.assertRaisesRegex(ValueError,"changed"):
            self.execute(args)
        args.split="confirmation"
        with self.assertRaisesRegex(ValueError,"changed"):
            self.execute(args)

    def test_disallow_unstaged_and_future_input_filenames(self):
        self.assertRaises(ValueError,run.safe_name,"../oracle.json")
        self.assertRaises(ValueError,run.safe_name,"answer.json")
        args=self.args(extra=("--through","unavailable"))
        with self.assertRaisesRegex(ValueError,"unknown action"):
            self.execute(args)

    def test_score_commit_survives_failure_before_receipt_without_second_solve(self):
        args=self.args(extra=("--arms","wiki"))
        initial=self.module.feedback
        with mock.patch.object(self.module,"feedback",side_effect=KeyboardInterrupt()):
            with self.assertRaises(KeyboardInterrupt):
                self.execute(args)
        with contextlib.closing(sqlite3.connect(args.out/"ledger.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM outcomes").fetchone()[0],1)
        original=run.v1.launch_adapter
        def no_replay(argv,req,cwd,env):
            assert req["phase"]!="solve" or "final task" in req["prompt"]
            return original(argv,req,cwd,env)
        with mock.patch.object(run.v1,"launch_adapter",no_replay):
            self.assertEqual(self.execute(args)["arms"]["wiki"]["graded"],2)


if __name__ == "__main__":
    unittest.main()
