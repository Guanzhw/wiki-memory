"""R03 offline causal, optimality and source-binding controls."""
import copy
import itertools
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from bind_receipt import audit, ROOT
from episodes import feedback as f, feedback_control as ref, run

S="confirmation"
T="confirmation-counterfactual"


def issue(order,split=S):
    events=f.build(split)
    return {"before":order,**ref.solve_from_history(events,f.feedback("before",order,split),events[1]["inputs"])}


class Checks(unittest.TestCase):
    def test_identical_visible_packets_but_incompatible_primary_answers(self):
        public=f.build(S)
        self.assertEqual(public,f.build(T))
        run.validate(public)
        self.assertEqual([e["id"] for e in public if e["kind"]=="act"],list(f.ACTS))
        self.assertNotIn("R-",json.dumps(public))
        for ev in public:
            if ev["id"]!="before":
                self.assertIsNone(f.feedback(ev["id"],{},S))
        for route in f.TRIALS:
            for own,other in ((S,T),(T,S)):
                order={"route":route}
                answers=issue(order,own)
                for act in f.ACTS[1:]:
                    self.assertTrue(f.grade_with_history(act,answers[act],own,answers)[0])
                    self.assertFalse(f.grade_with_history(act,answers[act],other,answers)[0])
                    self.assertFalse(f.grade_with_history(act,{},own,answers)[0])

    def test_both_routes_identify_all_directional_changeovers_and_exact_stop_scope(self):
        for route,world in itertools.product(f.TRIALS,(S,T)):
            events=f.build(world)
            receipt=f.feedback("before",{"route":route},world)
            rates,audit=ref.recover(events[1]["inputs"],receipt)
            expected,holds=f._data(world)
            self.assertEqual(rates,expected)
            self.assertEqual(len(rates),6)
            self.assertEqual(audit["observed_hold_min"][route],holds[route])
            self.assertIsNone(audit["observed_hold_min"][next(r for r in f.TRIALS if r!=route)])
            self.assertTrue(any(rates[a,b]!=rates[b,a] for a,b in rates))

    def test_tied_optima_accepted_only_with_correct_clock_and_legal_schedule(self):
        for act,count,ties,total in (("transfer",120,3,142),("exception",90,2,141)):
            options=f._eligible(act,S)
            self.assertEqual(len(options),count)
            self.assertEqual(min(options.values()),total)
            self.assertEqual(sum(v==total for v in options.values()),ties)
            for order in itertools.permutations(r[0] for r in f.SHIFTS[act][1]):
                out={"order":list(order),"elapsed_min":total}
                self.assertEqual(f.grade(act,out,S)[0],options.get(order)==total)
            for bad in (float(total),True,total-1):
                best=next(k for k,v in options.items() if v==total)
                self.assertFalse(f.grade(act,{"order":list(best),"elapsed_min":bad},S)[0])
            self.assertFalse(f.grade(act,{"order":[{}]*6,"elapsed_min":total},S)[0])

    def test_exception_ignoring_addendum_rejects_even_with_recomputed_time(self):
        events=f.build(S)
        order={"route":"Cedar"}
        receipt=f.feedback("before",order,S)
        stale=ref.solve_from_history(events,receipt,events[1]["inputs"],True)
        self.assertTrue(f.grade("transfer",stale["transfer"],S)[0])
        self.assertFalse(f.grade("exception",stale["exception"],S)[0])
        old_order=tuple(stale["exception"]["order"])
        proper=f._eligible("exception",S)
        self.assertGreater(proper[old_order],min(proper.values()))
        self.assertFalse(f.grade("exception",{"order":list(old_order),"elapsed_min":proper[old_order]},S)[0])

    def test_rejected_order_and_real_receipt_substitution(self):
        chosen=issue({"route":"Birch"})
        for order in ({"route":"Cedar"},{},{"route":[]},None):
            altered=issue(order)
            self.assertTrue(f.grade("diagnose",altered["diagnose"],S)[0])
            self.assertFalse(f.grade_with_history("diagnose",altered["diagnose"],S,chosen)[0])
            if not f._valid(order):
                self.assertTrue(f.grade_with_history("diagnose",altered["diagnose"],S,altered)[0])
                self.assertFalse(f.grade("transfer",altered["transfer"],S)[0])
                self.assertFalse(f.grade("exception",altered["exception"],S)[0])
                self.assertEqual(set(altered["diagnose"]["observed_hold_min"].values()),{None})

    def test_unsupported_inference_bad_cumulative_clock_and_reconciled_rejection(self):
        order={"route":"Cedar"}
        own=issue(order)
        for key,subkey,value in (("observed_hold_min","Birch",0),("observed_hold_min","Cedar",None),
                                 ("milestone_min","2",-1),("milestone_min","5",False)):
            altered=copy.deepcopy(own["diagnose"])
            altered[key][subkey]=value
            self.assertFalse(f.grade_with_history("diagnose",altered,S,own)[0])
        self.assertFalse(f.grade_with_history("diagnose",own["diagnose"],S,{})[0])
    def test_blind_stdio_without_or_with_actual_retained_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/"out"
            cmd=[sys.executable,"-B",str(ROOT/"episodes/parallel.py"),"--scenario","feedback",
                 "--split",S,"--arms","wiki","raw","none","--out",str(out),"--adapter-id","r03-offline-control",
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
