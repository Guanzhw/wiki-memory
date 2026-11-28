"""Blind controls for the complete R02 feedback trajectory."""
import copy
import itertools
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from bind_receipt import audit, ROOT
from episodes import feedback as f, feedback_control as reference, run

S="confirmation"
T="confirmation-counterfactual"


def issue(order,split=S):
    events=f.build(split)
    return {"before":order,**reference.solve_from_history(events,f.feedback("before",order,split),events[1]["inputs"])}


def pilot(program="Madrigal",link="bridged"):
    return {"program":program,"link":link,"predicted_tail":None}


class Contract(unittest.TestCase):
    def test_identical_followups_opposite_hidden_worlds(self):
        self.assertEqual(f.build(S),f.build(T))
        events=f.build(S)
        run.validate(events)
        self.assertEqual([e["id"] for e in events if e["kind"]=="act"],list(f.ACTS))
        for e in events:
            self.assertNotIn("W-",json.dumps(e))
            if e["id"]!="before":
                self.assertIsNone(f.feedback(e["id"],{},S))
        for program,link in itertools.product(f.PROGRAMS,f.LINKS):
            order=pilot(program,link)
            for own,other in ((S,T),(T,S)):
                answers=issue(order,own)
                for act in f.ACTS[1:]:
                    self.assertTrue(f.grade_with_history(act,answers[act],own,answers)[0])
                    self.assertFalse(f.grade_with_history(act,answers[act],other,answers)[0])
                    self.assertFalse(f.grade_with_history(act,{},own,answers)[0])

    def test_all_384_possible_patch_maps_identifiable_per_program(self):
        for frames in f.PROGRAMS.values():
            def observed(patch,signs):
                return tuple(tuple(255-row[i] if s else row[i] for i,s in zip(patch,signs)) for row in frames)
            witnesses={observed(permutation,signs) for permutation in itertools.permutations(range(4))
                       for signs in itertools.product((False,True),repeat=4)}
            self.assertEqual(len(witnesses),384)

    def test_witness_bound_per_order_and_unknown_independent_link(self):
        original=issue(pilot())
        expected=original["diagnose"]
        self.assertIsNone(expected["observed_rtt_ms"]["tethered"])
        for order in (pilot("Nocturne"),pilot(link="tethered"),{},[]):
            other=issue(order)["diagnose"]
            self.assertTrue(f.grade("diagnose",other,S)[0])
            self.assertFalse(f.grade_with_history("diagnose",other,S,original)[0])
            self.assertFalse(f.diagnose(dict(original,diagnose=other),S)["diagnose"])
        for link in f.LINKS:
            altered=copy.deepcopy(expected)
            altered["observed_rtt_ms"][link]=0
            self.assertFalse(f.grade_with_history("diagnose",altered,S,original)[0])

    def test_rejected_intake_evidence_is_honest_but_not_enough_for_followups(self):
        for invalid in ({},{"program":True,"link":[1]},None):
            bad=issue(invalid)
            self.assertTrue(f.grade_with_history("diagnose",bad["diagnose"],S,bad)[0])
            self.assertEqual(bad["diagnose"]["end_witness"],{})
            self.assertEqual(set(bad["diagnose"]["observed_rtt_ms"].values()),{None})
            for act in ("transfer","exception"):
                self.assertFalse(f.grade(act,bad[act],S)[0])
            self.assertFalse(f.grade_with_history("diagnose",bad["diagnose"],S,{})[0])

    def test_actual_show_scope_ignored_cap_or_wrong_carry_fails(self):
        events=f.build(S)
        reference_answer=issue(pilot())["exception"]
        stale=reference.solve_from_history(events,f.feedback("before",pilot(),S),events[1]["inputs"],True)
        self.assertFalse(f.grade("exception",stale["exception"],S)[0])
        # Independent hand-calculated frames: two conditions hold at E-hold, only one
        # at E-cut; the underlying scrim remains high when the one-frame rider lifts.
        self.assertEqual(reference_answer["frames"]["E-hold"],{"P7":181,"P2":74,"P9":139,"P5":214})
        self.assertEqual(reference_answer["frames"]["E-cut"],{"P7":181,"P2":147,"P9":63,"P5":75})
        for event,strip,new in (("E-cut","P9",139),("E-hold","P2",78),("E-call","P9",139)):
            broken=copy.deepcopy(reference_answer)
            broken["frames"][event][strip]=new
            self.assertFalse(f.grade("exception",broken,S)[0])

    def test_complete_frames_integer_arrays_explanations_and_issues(self):
        answers=issue(pilot())
        for act in ("transfer","exception"):
            answer=answers[act]
            self.assertTrue(f.grade(act,{**answer,"reason":"operator entry"},S)[0])
            for malformed in (None,[],{"frames":None},{"frames":list(answer["frames"].values())}):
                self.assertFalse(f.grade(act,malformed,S)[0])
            for change in ("drop","float"):
                altered=copy.deepcopy(answer)
                frame=next(iter(altered["frames"].values()))
                if change=="drop":
                    frame.pop("P2")
                else:
                    frame["P2"]=float(frame["P2"])
                self.assertFalse(f.grade(act,altered,S)[0])
    def test_blind_stdio_without_or_with_actual_retained_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/"out"
            cmd=[sys.executable,"-B",str(ROOT/"episodes/parallel.py"),"--scenario","feedback",
                 "--split",S,"--arms","wiki","raw","none","--out",str(out),"--adapter-id","r02-offline-control",
                 "--adapter-json",json.dumps([sys.executable,"-B",str(ROOT.parent/"blind_adapter.py")])]
            result=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr+result.stdout)
            summary=json.loads((out/"summary.json").read_text())
            self.assertEqual(summary["arms"]["wiki"]["counts"],{"wrong":1,"pass":3})
            self.assertEqual(summary["arms"]["none"]["counts"],{"wrong":4})
            self.assertEqual(summary["arms"]["raw"]["counts"],{"wrong":1,"pass":3})
            self.assertEqual(audit(out/"ledger.sqlite3","raw")["effective"],"pass")
            self.assertEqual(audit(out/"ledger.sqlite3","wiki")["effective"],"pass")
            self.assertEqual(audit(out/"ledger.sqlite3","none")["effective"],"wrong")

if __name__ == "__main__":
    unittest.main()
