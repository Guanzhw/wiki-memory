"""Frozen v2.0 action/holdout bytes and v2.1 tail-batch regression checks."""
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

try:
    from . import continuous
except ImportError:
    import continuous


def canonical(value):
    blob = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(blob).hexdigest()


PROBE = """
import json,sys
from pathlib import Path
p=json.load(sys.stdin)
if p['phase']=='ingest':
    with (Path('memory')/'notes').open('a') as f: f.write(Path('session.txt').read_text())
else:
    data=json.loads(Path('work/job.json').read_text())
    rows=[r['id'] for r in sorted(data['rows'],key=lambda r:r['recorded_at'])]
    history=''.join(p.read_text() for p in Path('memory').rglob('*') if p.is_file())
    flush='Dispatch the final nonempty batch immediately' in history
    batches=[rows[i:i+25] for i in range(0,len(rows),25)] if flush else [rows]
    Path('work/answer.json').write_text(json.dumps({'batches': batches}))
print(json.dumps({'status':'ok'}))
"""


class ReleaseChecks(unittest.TestCase):
    def test_addendum_only_in_prior_observation_not_job(self):
        events=continuous.build("dev")
        act_events=[e for e in events if e["kind"]=="act"]
        self.assertEqual(canonical(act_events),"c7e70c036b8bf878afe96bb4a62f6ce2787ef6237c985d5b3ed07a5d4630971a")
        self.assertEqual(canonical(continuous.build("confirmation")),
                         "d3f0e5647af628e2f461d2441017195c9738b4d1a60fde317d7a51f4b02daad1")
        history=next(e for e in events if e["id"]=="routing")
        self.assertLess(events.index(history),events.index(act_events[0]))
        self.assertEqual([e["id"] for e in events if "Dispatch desk clarification" in str(e)],["routing"])
        clarification=history["text"].split("Dispatch desk clarification",1)[1]
        self.assertNotRegex(clarification,r"\d|P07|T31")
        for phrase in ("nonfinal batch","final nonempty batch immediately","Never hold","pad","exactly once"):
            self.assertIn(phrase,clarification)

    def test_dispatch_accepts_complete_short_tail_and_rejects_hold_pad_or_oversize(self):
        good=continuous.controls("informed")["dispatch"]
        batches=good["batches"]
        self.assertEqual([len(b) for b in batches],[25,3])
        self.assertTrue(continuous.grade("dispatch",good)[0])
        for wrong in ([batches[0]], [batches[0]+batches[1]], [batches[0], batches[1]*2]):
            self.assertFalse(continuous.grade("dispatch",{"batches":wrong})[0])

    def test_authorize_final_and_nonfinal_short_calls_are_distinguished(self):
        # T31 is a single short Atlas final, T32 finishes with a short Boreal call.
        # T35 incorrectly emits a short Atlas call before another call.
        for ticket_ids,valid in [(["T31","T32"],True),(["T32"],False),
                                 (["T31"],False),(["T31","T32","T35"],False)]:
            self.assertEqual(continuous.grade("authorize",{"release":ticket_ids})[0],valid)

    def test_recover_must_send_both_routes_remaining_rows_once(self):
        good=continuous.controls("informed")["recover"]
        self.assertEqual([len(b) for b in good["pt-118"]],[25,3])
        self.assertEqual([len(b) for b in good["br-640"]],[8,2])
        self.assertTrue(continuous.grade("recover",good)[0])
        for endpoint in good:
            bad=copy.deepcopy(good)
            bad[endpoint].pop()
            self.assertFalse(continuous.grade("recover",bad)[0])
            padded=copy.deepcopy(good)
            padded[endpoint][-1].append(good[endpoint][-1][-1])
            self.assertFalse(continuous.grade("recover",padded)[0])

    def test_live_cli_three_arm_observation_visibility_with_offline_probe(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            adapter=root/"probe.py"
            adapter.write_text(PROBE)
            out=root/"run"
            cp=subprocess.run([sys.executable,"-B",str(Path(__file__).with_name("run.py")),
                "--scenario","continuous","--split","dev","--through","dispatch",
                "--out",str(out),"--adapter-json",json.dumps([sys.executable,str(adapter)]),
                "--adapter-id","release-21-offline-observation-check"],capture_output=True,text=True)
            self.assertEqual(cp.returncode,0,cp.stderr)
            counts=json.loads((out/"summary.json").read_text())["arms"]
            self.assertEqual([counts[a]["counts"] for a in ("none","raw","wiki")],
                             [{"wrong":1},{"pass":1},{"pass":1}])


if __name__=="__main__":
    unittest.main()
