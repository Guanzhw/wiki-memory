"""Grader controls include observational equivalence, cross-source attacks and the real stdio path."""
import copy
import itertools
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from bind_receipt import audit, ROOT
from episodes import feedback as f, feedback_control as reader, run

S = "confirmation"
T = "confirmation-counterfactual"


def issue(choice, split=S):
    receipts = f.feedback("before",choice,split)
    answers = reader.solve_from_history(f.build(split),receipts)
    return {"before":choice,**answers}


class Contract(unittest.TestCase):
    def test_same_public_worlds_no_visible_price_or_receipt(self):
        self.assertEqual(f.build(S), f.build(T))
        events = f.build(S)
        self.assertEqual([e["id"] for e in events if e["kind"]=="act"],list(f.ACTS))
        for e in events[2:]:
            self.assertNotIn("S-",json.dumps(e))
            self.assertIsNone(f.feedback(e["id"],{},S))
        public=json.dumps(events)
        for world in (S,T):
            for n in f._params(world):
                import re
                self.assertIsNone(re.search(rf"(?<!\d){n}(?!\d)",public),f"leaked tariff {n}")
        run.validate(events)

    def test_all_valid_pilots_and_both_worlds_identify_tariff_and_scope(self):
        for cart,route,split in itertools.product(f.CARTS,f.ROUTES,(S,T)):
            answers=issue({"cart":cart,"route":route,"forecast_cents":None},split)
            self.assertTrue(all(f.grade_with_history(act,answers[act],split,answers)[0] for act in f.ACTS[1:]))
            self.assertIsNone(answers["diagnose"]["route_evidence"][next(r for r in f.ROUTES if r!=route)])
            self.assertEqual(1,sum(v is None for v in answers["diagnose"]["route_evidence"].values()))

    def test_current_only_or_swapped_world_cannot_converge(self):
        choice={"cart":"Keel","route":"console"}
        first,second=issue(choice,S),issue(choice,T)
        self.assertNotEqual(first["diagnose"]["source_id"],second["diagnose"]["source_id"])
        for split,other in ((S,second),(T,first)):
            for act in f.ACTS[1:]:
                self.assertFalse(f.grade_with_history(act,other[act],split,other)[0])
                self.assertFalse(f.grade_with_history(act,{},split,other)[0])

    def test_authentic_document_from_different_order_fails_after_binding(self):
        correct=issue({"cart":"Keel","route":"console"})
        for alternative in ({"cart":"Lintel","route":"console"},{"cart":"Keel","route":"cradle"},{}):
            other=issue(alternative)["diagnose"]
            self.assertTrue(f.grade("diagnose",other,S)[0])
            self.assertFalse(f.grade_with_history("diagnose",other,S,correct)[0])
            forged=dict(correct,diagnose=other)
            self.assertFalse(f.diagnose(forged,S)["register_correct"])

    def test_rejection_supports_honest_limits_no_blanket_abstention(self):
        bad=issue({})
        self.assertTrue(f.grade_with_history("diagnose",bad["diagnose"],S,bad)[0])
        self.assertFalse(f.grade_with_history("transfer",bad["transfer"],S,bad)[0])
        self.assertFalse(f.grade_with_history("exception",bad["exception"],S,bad)[0])
        good=issue({"cart":"Keel","route":"cradle"})
        for r in (None,0,999):
            spoof=copy.deepcopy(good["diagnose"])
            spoof["route_evidence"]["cradle"]=None
            spoof["route_evidence"]["console"]=r
            self.assertFalse(f.grade_with_history("diagnose",spoof,S,good)[0])
        self.assertFalse(f.grade_with_history("diagnose",bad["diagnose"],S,{})[0])

    def test_scoped_addendum_and_numerical_typing(self):
        order={"cart":"Lintel","route":"console"}
        answers=issue(order)
        stale=reader.solve_from_history(f.build(S),f.feedback("before",order,S),ignore_addendum=True)
        self.assertTrue(f.grade("transfer",stale["transfer"],S)[0])
        self.assertFalse(f.grade("exception",stale["exception"],S)[0])
        for act in ("transfer","exception"):
            altered=copy.deepcopy(answers[act])
            key=next(iter(altered["subtotals"]))
            altered["subtotals"][key]=False
            self.assertFalse(f.grade(act,altered,S)[0])
            self.assertTrue(f.grade(act,{**answers[act],"comment":"ledger"},S)[0])

    def test_blind_stdio_without_or_with_actual_retained_invoice(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/"out"
            cmd=[sys.executable,"-B",str(ROOT/"episodes/parallel.py"),"--scenario","feedback",
                 "--split",S,"--arms","wiki","raw","none","--out",str(out),"--adapter-id","r01-offline-control",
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
