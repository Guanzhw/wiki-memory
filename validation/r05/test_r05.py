"""R05 causal controls and complete-trajectory validation."""
import copy
import itertools
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from bind_receipt import audit,ROOT
from episodes import feedback as f,feedback_control as reference,run

S="confirmation"
T="confirmation-counterfactual"

def issue(order,world=S):
    events=f.build(world)
    return {"before":order,**reference.solve_from_history(events,f.feedback("before",order,world),events[1]["inputs"])}

class Checks(unittest.TestCase):
    def test_visible_packets_identical_and_world_specific_answers_not_interchangeable(self):
        self.assertEqual(f.build(S),f.build(T))
        run.validate(f.build(S))
        self.assertEqual([e["id"] for e in f.build(S) if e["kind"]=="act"],list(f.ACTS))
        self.assertNotIn("BK-",json.dumps(f.build(S)))
        for name,world in itertools.product(f.SERIES,(S,T)):
            answers=issue({"series":name},world)
            other=T if world==S else S
            for act in f.ACTS[1:]:
                self.assertTrue(f.grade_with_history(act,answers[act],world,answers)[0])
                self.assertFalse(f.grade_with_history(act,answers[act],other,answers)[0])
                self.assertFalse(f.grade_with_history(act,{},world,answers)[0])
                self.assertIsNone(f.feedback(act,{},world))

    def test_either_series_distinguishes_all_24_possible_legacy_policies(self):
        for series in f.SERIES:
            entries=f._ballot(series)
            observed=set()
            for perm in itertools.permutations(range(4)):
                signature=[]
                for left,right in zip(entries[::2],entries[1::2]):
                    self.assertEqual(left[0],right[0])
                    signature.append(max((left,right),key=lambda r:tuple(r[2][i] for i in perm))[1])
                observed.add(tuple(signature))
            self.assertEqual(len(observed),24)
            for w in (S,T):
                order={"series":series}
                rules,doc=reference.recover(f.build(w)[1]["inputs"],f.feedback("before",order,w))
                self.assertEqual(rules,[tuple(f.FIELDS[i] for i in f._priority(w))])
                self.assertEqual(len(doc["issued_winners"]),6)
                self.assertEqual(sum(x is None for x in doc["closeout_by_series"].values()),1)

    def test_transfer_ties_preference_fallback_and_full_queue(self):
        result=issue({"series":"Apricot"})["transfer"]
        self.assertEqual(result["queue"],["G28","L57","P79","D13","J32","T81","N64","X94"])
        self.assertEqual(result["assignments"],{"D13":None,"G28":"Van","J32":"North","L57":"Loft",
                                              "N64":None,"P79":"North","T81":None,"X94":None})
        for act in ("transfer","exception"):
            result=issue({"series":"Juniper"})[act]
            a=copy.deepcopy(result);a["queue"][0:2]=a["queue"][1::-1]
            self.assertFalse(f.grade(act,a,S)[0])
            b=copy.deepcopy(result);b["assignments"].pop(b["queue"][-1])
            self.assertFalse(f.grade(act,b,S)[0])

    def test_reserve_release_is_observable_and_does_not_upgrade_previous_awards(self):
        events=f.build(S);choice={"series":"Juniper"};receipt=f.feedback("before",choice,S)
        right=reference.solve_from_history(events,receipt,events[1]["inputs"])
        stale=reference.solve_from_history(events,receipt,events[1]["inputs"],True)
        self.assertEqual(right["transfer"],stale["transfer"])
        self.assertFalse(f.grade("exception",stale["exception"],S)[0])
        d=right["exception"]["assignments"]
        self.assertEqual(d,{"B12":None,"D25":None,"F38":None,"H47":"North","K59":None,
                            "M66":"Van","S72":"North","W83":"Loft"})
        for crew,dest in (("H47",None),("W83","North"),("D25","North")):
            bad=copy.deepcopy(right["exception"]);bad["assignments"][crew]=dest
            self.assertFalse(f.grade("exception",bad,S)[0])

    def test_same_arm_receipt_prevents_cross_docket_substitution(self):
        actual=issue({"series":"Apricot"})
        for order in ({"series":"Juniper"},{}):
            alternative=issue(order)["diagnose"]
            self.assertTrue(f.grade("diagnose",alternative,S)[0])
            self.assertFalse(f.grade_with_history("diagnose",alternative,S,actual)[0])
        for key in f.SERIES:
            bad=copy.deepcopy(actual["diagnose"]);bad["closeout_by_series"][key]="unverified"
            self.assertFalse(f.grade_with_history("diagnose",bad,S,actual)[0])
        bad=copy.deepcopy(actual["diagnose"]);bad["issued_winners"].pop(next(iter(bad["issued_winners"])))
        self.assertFalse(f.grade_with_history("diagnose",bad,S,actual)[0])

    def test_rejected_and_absent_histories_distinguished(self):
        for invalid in (None,{"series":[]},{}):
            out=issue(invalid)
            source=out["diagnose"]
            self.assertEqual(source["issued_winners"],{})
            self.assertEqual(set(source["closeout_by_series"].values()),{None})
            self.assertFalse(f.grade_with_history("diagnose",source,S,{})[0])
            self.assertTrue(f.grade_with_history("diagnose",source,S,out)[0])
            for act in ("transfer","exception"):self.assertFalse(f.grade(act,out[act],S)[0])
    def test_blind_stdio_without_or_with_actual_retained_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/"out"
            cmd=[sys.executable,"-B",str(ROOT/"episodes/parallel.py"),"--scenario","feedback",
                 "--split",S,"--arms","wiki","raw","none","--out",str(out),"--adapter-id","r05-offline-control",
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
