"""Original v2 CLI -> fresh readback CLI, no network or model."""
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parent
PYTHON=[sys.executable,"-B"]
WRITER="""import json
from pathlib import Path
import sys
p=json.load(sys.stdin)
if p['phase']=='solve':
    (Path(p['work_dir'])/'answer.json').write_text('{}')
else:
    notes=Path(p['memory_dir'])/'notes'
    with notes.open('a') as stream:
        stream.write(Path(p['history_file']).read_text()+'\\n')
print(json.dumps({'status':'ok','metrics':{'tool_calls':1}}))
"""
READER="""import json
from pathlib import Path
import sys
p=json.load(sys.stdin)
assert p['phase']=='solve' and p['arm']=='wiki'
assert all(s not in str(p) for s in ('ledger.sqlite3','source_task_sha256','graded_at','replay_ids":[','boreal-rollout'))
assert set(p)=={'protocol','phase','arm','memory_dir','work_dir','prompt','index'}
assert 'Reconcile these completed calls' in p['prompt']
assert not Path('session.txt').exists()
work=Path(p['work_dir'])
assert set(x.name for x in work.iterdir())=={'job.json'}
job=json.loads((work/'job.json').read_text())
notes=(Path(p['memory_dir'])/'notes').read_text()
assert '"own_submission": {}' in notes and 'Readings we pushed' in notes
assert 'Boreal migration sign-off' not in notes and 'A28' not in notes
assert 'official_reason' not in notes
observed={x for call in job['accepted_http'] for x in call['wire_order'][25:]}
answer={'replay_ids':sorted(observed.difference(job['manually_recovered']))}
(work/'answer.json').write_text(json.dumps(answer))
print(json.dumps({'status':'ok','metrics':{'tool_calls':2}}))
"""


class ReadbackChecks(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root=Path(td.name)
        self.writer=self.root/"original.py"
        self.writer.write_text(WRITER)
        self.reader=self.root/"reader.py"
        self.reader.write_text(READER)
        self.donor=self.root/"source"
        self.out=self.root/"reader-run"
        cp=subprocess.run(PYTHON+[str(ROOT/'run.py'),'--out',str(self.donor),'--split','dev',
            '--scenario','continuous','--arms','wiki','--adapter-id','locked-v2-writer',
            '--adapter-json',json.dumps([sys.executable,str(self.writer)])],capture_output=True,text=True)
        self.assertEqual(cp.returncode,0,cp.stderr)
        self.pin=hashlib.sha256((self.donor/'ledger.sqlite3').read_bytes()).hexdigest()
        self.cmd=PYTHON+[str(ROOT/'readback.py'),'--donor',str(self.donor),'--scenario','continuous',
            '--arm','wiki','--act','reconcile','--same-writer-id','locked-v2-writer','--solver-id','controlled-reader',
            '--adapter-json',json.dumps([sys.executable,str(self.reader)]),'--out',str(self.out)]

    def invoke(self, flags=None, pin=True):
        extra=['--donor-sha256',self.pin] if pin else []
        return subprocess.run(self.cmd+extra+(flags or []),capture_output=True,text=True)

    def test_integrated_one_fresh_action_no_future_or_gold_and_repeat(self):
        cp=self.invoke()
        self.assertEqual(cp.returncode,0,cp.stderr)
        summary=self.out/'readback-summary.json'
        initial=summary.read_bytes()
        saved=json.loads(initial)
        self.assertEqual(saved["status"],"pass")
        self.assertEqual(saved["new_ingest_stages"],0)
        self.assertEqual(saved["new_solve_cost"]["adapter_completed"],1)
        self.assertEqual(saved["new_solve_cost"]["metrics"]["tool_calls"]["total"],2)
        self.assertEqual(saved["source"]["original_prefix_write_cost"]["adapter_completed"],4)
        self.assertEqual(saved["source"]["pre_action_stage"],["continuous","wiki","ingest",4])
        self.assertNotIn("outcomes",saved["source"])
        self.assertEqual(self.invoke().returncode,0)
        self.assertEqual(summary.read_bytes(),initial)
        self.assertEqual(self.pin,hashlib.sha256((self.donor/'ledger.sqlite3').read_bytes()).hexdigest())
        with sqlite3.connect(self.out/'readback.sqlite3') as db:
            self.assertEqual(db.execute("SELECT phase,ordinal FROM stages").fetchall(),[('solve',5)])

    def test_modified_donor_refused_before_new_output(self):
        with sqlite3.connect(self.donor/'ledger.sqlite3') as db:
            db.execute("UPDATE stages SET snapshot=X'1234' WHERE phase='ingest' AND ordinal=4")
        cp=self.invoke()
        self.assertEqual(cp.returncode,2)
        self.assertIn("SHA-256 differs",cp.stderr)
        self.assertFalse(self.out.exists())

    def test_capture_digest_and_writer_identity_required(self):
        sidecar=self.donor/'ledger.sqlite3.sha256'
        if not sidecar.exists():
            sidecar.write_text(self.pin+'\n')
        self.assertEqual(self.invoke(pin=False).returncode,0)
        cp=self.invoke(['--same-writer-id','unrelated'])
        self.assertIn('writer identity',cp.stderr)
        self.writer.write_text(WRITER+'\n')
        cp=self.invoke()
        self.assertIn('writer, command',cp.stderr)

    def test_incomplete_donor_and_other_arms_rejected(self):
        cp=self.invoke(['--arm','raw'])
        self.assertIn('incompatible donor',cp.stderr)
        with sqlite3.connect(self.donor/'ledger.sqlite3') as db:
            db.execute('DELETE FROM outcomes WHERE pos=(SELECT MAX(pos) FROM outcomes)')
        current=hashlib.sha256((self.donor/'ledger.sqlite3').read_bytes()).hexdigest()
        cp=self.invoke(['--donor-sha256',current])
        self.assertIn('complete graded',cp.stderr)
        self.assertFalse(self.out.exists())


    def test_all_scenario_cli_donor_is_scoped_and_must_be_fully_graded(self):
        donor=self.root/"all"
        cp=subprocess.run(PYTHON+[str(ROOT/"run.py"),"--out",str(donor),"--scenario","all","--split","dev",
            "--arms","none","raw","wiki","--adapter-id","locked-v2-writer","--adapter-json",
            json.dumps([sys.executable,str(self.writer)])],capture_output=True,text=True)
        self.assertEqual(cp.returncode,0,cp.stderr)
        ledger=donor/"ledger.sqlite3"
        def run_donor(out,*options):
            flags=["--donor",str(donor),"--out",str(out),"--donor-sha256",hashlib.sha256(ledger.read_bytes()).hexdigest()]
            return self.invoke([*flags,*options],pin=False)
        # Same position numbers exist in all three scenarios. Only the requested
        # project's writer state, public task and result may reach this reader.
        good=self.root/"good"
        cp=run_donor(good)
        self.assertEqual(cp.returncode,0,cp.stderr)
        report=json.loads((good/"readback-summary.json").read_text())
        self.assertEqual(report["source"]["pre_action_stage"],["continuous","wiki","ingest",4])
        self.assertEqual(report["new_solve_cost"]["adapter_started"],1)
        self.assertEqual(report["status"],"pass")
        bad=self.root/"bad"
        cp=run_donor(bad,"--scenario","feedback","--act","reconcile")
        self.assertEqual(cp.returncode,2)
        self.assertIn("unknown action",cp.stderr)
        self.assertFalse(bad.exists())
        # Duplicating the requested actual ID under another project cannot satisfy
        # that project's independent ordered action IDs, even with a fresh hash.
        with sqlite3.connect(ledger) as db:
            db.execute("UPDATE outcomes SET event_id='reconcile' WHERE project='feedback' AND arm='wiki' AND event_id='before'")
        cp=run_donor(bad)
        self.assertIn("complete graded",cp.stderr)
        self.assertFalse(bad.exists())
        with sqlite3.connect(ledger) as db:
            db.execute("UPDATE outcomes SET event_id='before' WHERE project='feedback' AND arm='wiki' AND event_id='reconcile'")
            db.execute("DELETE FROM stages WHERE task='travel' AND arm='raw' AND ordinal=1 AND phase='ingest'")
        cp=run_donor(bad)
        self.assertIn("stage keys",cp.stderr)
        self.assertFalse(bad.exists())


if __name__=="__main__":
    unittest.main()
