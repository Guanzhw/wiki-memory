"""R04 offline source, arithmetic, identity, boundary and causal controls."""
import copy
import itertools
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from bind_receipt import audit,ROOT
from episodes import feedback as f,feedback_control as ref,run

S="confirmation"
T="confirmation-counterfactual"

def issue(order,world=S):
    events=f.build(world)
    return {"before":order,**ref.solve_from_history(events,f.feedback("before",order,world),events[1]["inputs"])}

class Checks(unittest.TestCase):
    def test_each_real_plan_across_opposite_worlds(self):
        self.assertEqual(f.build(S),f.build(T))
        run.validate(f.build(S))
        self.assertEqual([e["id"] for e in f.build(S) if e["kind"]=="act"],list(f.ACTS))
        self.assertNotIn("CS-",json.dumps(f.build(S)))
        for plan,own in itertools.product(f.PLANS,(S,T)):
            order={"plan":plan}
            answers=issue(order,own)
            other=T if own==S else S
            for act in f.ACTS[1:]:
                self.assertTrue(f.grade_with_history(act,answers[act],own,answers)[0])
                self.assertFalse(f.grade_with_history(act,answers[act],other,answers)[0])
                self.assertFalse(f.grade_with_history(act,{},own,answers)[0])
                self.assertIsNone(f.feedback(act,{},own))

    def test_each_plan_uniquely_calibrates_five_distinct_station_counters(self):
        for plan,world in itertools.product(f.PLANS,(S,T)):
            public=f.build(world)
            points,source=ref.recover(public[1]["inputs"],f.feedback("before",{"plan":plan},world))
            self.assertEqual(set(points),set(f.STATIONS))
            params,queues=f._data(world)
            for name,obs in points.items():
                self.assertEqual(2,len(set(t for _,t in obs)))
                self.assertEqual(2,len(set(x for x,_ in obs)))
                rate,intercept=params[name]
                for x,t in obs:self.assertEqual(x,rate*t+intercept)
            self.assertEqual(sum(v is None for v in source["inspected_delay_ms"].values()),4)
            self.assertEqual(source["inspected_delay_ms"][f.PLANS[plan][1]],queues[plan])

    def test_known_tie_net_times_rules_and_ranking(self):
        a=issue({"plan":"Morning"})
        t=a["transfer"]["classification"]
        self.assertEqual({key:(r["net_sec"],r["rank"]) for key,r in t.items()},
                         {"R14":(137,1),"A38":(137,1),"K22":(140,4),"N61":(138,3)})
        for key,field,val in (("N61","rank",2),("A38","net_sec",146),("R14","rank",2),("K22","net_sec",True)):
            broken=copy.deepcopy(a["transfer"]);broken["classification"][key][field]=val
            self.assertFalse(f.grade("transfer",broken,S)[0])

    def test_exception_scope_small_hold_floor_confirmed_penalties(self):
        events=f.build(S);choice={"plan":"Evening"}
        receipt=f.feedback("before",choice,S)
        correct=ref.solve_from_history(events,receipt,events[1]["inputs"])
        stale=ref.solve_from_history(events,receipt,events[1]["inputs"],True)
        self.assertEqual(correct["transfer"],stale["transfer"])
        self.assertFalse(f.grade("exception",stale["exception"],S)[0])
        table=correct["exception"]["classification"]
        self.assertEqual({k:v["net_sec"] for k,v in table.items()},{"V73":150,"P26":154,"F48":151,"H95":159})
        for key,err in (("H95",4),("P26",-30),("F48",-21),("V73",-12)):
            bad=copy.deepcopy(correct["exception"]);bad["classification"][key]["net_sec"]+=err
            self.assertFalse(f.grade("exception",bad,S)[0])

    def test_substituting_real_alternate_plan_receipt_and_guess_fails(self):
        a=issue({"plan":"Morning"})
        for order in ({"plan":"Evening"},{}):
            other=issue(order)["diagnose"]
            self.assertTrue(f.grade("diagnose",other,S)[0])
            self.assertFalse(f.grade_with_history("diagnose",other,S,a)[0])
        for site in f.STATIONS:
            changed=copy.deepcopy(a["diagnose"])
            changed["inspected_delay_ms"][site]=0
            self.assertFalse(f.grade_with_history("diagnose",changed,S,a)[0])
        changed=copy.deepcopy(a["diagnose"]);changed["reed"]["trail"]=None
        self.assertFalse(f.grade_with_history("diagnose",changed,S,a)[0])

    def test_rejected_honest_scope_and_missing_actual_history(self):
        for invalid in (None,{"plan":[]},{}):
            a=issue(invalid)
            self.assertTrue(f.grade_with_history("diagnose",a["diagnose"],S,a)[0])
            self.assertEqual(set(a["diagnose"]["inspected_delay_ms"].values()),{None})
            self.assertFalse(f.grade_with_history("diagnose",a["diagnose"],S,{})[0])
            for act in ("transfer","exception"): self.assertFalse(f.grade(act,a[act],S)[0])
    def test_blind_stdio_without_or_with_actual_retained_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/"out"
            cmd=[sys.executable,"-B",str(ROOT/"episodes/parallel.py"),"--scenario","feedback",
                 "--split",S,"--arms","wiki","raw","none","--out",str(out),"--adapter-id","r04-offline-control",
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
