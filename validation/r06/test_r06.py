"""R06 blind transcript, calendar-identifiability and boundary controls."""
import copy
from datetime import date,timedelta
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
    def test_current_packets_identical_across_worlds_answers_incompatible(self):
        self.assertEqual(f.build(S),f.build(T))
        run.validate(f.build(S))
        self.assertEqual([e["id"] for e in f.build(S) if e["kind"]=="act"],list(f.ACTS))
        self.assertNotIn("LN-",json.dumps(f.build(S)))
        for week,world in itertools.product(f.WEEKS,(S,T)):
            a=issue({"week":week},world);opposite=T if world==S else S
            for act in f.ACTS[1:]:
                self.assertTrue(f.grade_with_history(act,a[act],world,a)[0])
                self.assertFalse(f.grade_with_history(act,a[act],opposite,a)[0])
                self.assertFalse(f.grade_with_history(act,{},world,a)[0])
                self.assertIsNone(f.feedback(act,{},world))

    def test_each_full_trial_identifies_every_possible_regular_route(self):
        for w in f.WEEKS:
            evidence=set()
            start=ref.weeks(f.build(S)[1]["inputs"])[w]
            self.assertEqual(start.weekday(),0)
            for mask in range(1,32):
                days={i for i in range(5) if mask&(1<<i)}
                for cutoff in ("12:00","15:00"):
                    trace=tuple((i in days,i in days and "14:00"<=cutoff) for i in range(5))
                    evidence.add(trace)
            self.assertEqual(len(evidence),62)
            for world in (S,T):
                receipt=f.feedback("before",{"week":w},world)
                policy,cert=ref.recover(f.build(world)[1]["inputs"],receipt)
                self.assertEqual({r:(set(days),f._mins(c)) for r,(days,c) in policy.items()},f._rules(world))
                self.assertEqual(len(cert["friday_register"]),4)
                self.assertEqual(sum(v is None for v in cert["returned_codes"].values()),1)
                # Chronological isolation includes the physical dates, not only the order of prompts.
                last=max(date.fromisoformat(v["boarded"]) for v in json.loads(receipt)["entries"])
                first=min(date.fromisoformat(row[1]) for batch in f.LOANS.values() for row in batch)
                self.assertLess(last,first)

    def test_leap_day_inclusive_cutoff_and_calendar_day_finish(self):
        a=issue({"week":"Alder"})["transfer"]
        loans=a["loans"]
        self.assertEqual(loans["AL-52"],{"first_board":"2028-02-28","second_board":"2028-02-29","delivery":"2028-03-01","on_time":True})
        self.assertEqual(loans["DE-74"],{"first_board":"2028-03-01","second_board":"2028-03-02","delivery":"2028-03-03","on_time":False})
        self.assertEqual(loans["GH-33"]["delivery"],"2028-03-04")
        self.assertEqual(loans["JM-69"]["delivery"],"2028-03-11")
        for field,value in (("on_time",1),("second_board","2028-03-01"),("first_board",None)):
            changed=copy.deepcopy(a);changed["loans"]["AL-52"][field]=value
            self.assertFalse(f.grade("transfer",changed,S)[0])

    def test_scoped_cancellations_makeup_cutoff_and_second_leg(self):
        public=f.build(S);receipt=f.feedback("before",{"week":"Linden"},S)
        a=ref.solve_from_history(public,receipt,public[1]["inputs"])
        old=ref.solve_from_history(public,receipt,public[1]["inputs"],True)
        self.assertEqual(old["transfer"],a["transfer"])
        self.assertFalse(f.grade("exception",old["exception"],S)[0])
        rows=a["exception"]["loans"]
        self.assertEqual(rows["FP-31"]["first_board"],"2028-04-03")
        self.assertEqual(rows["DT-29"]["first_board"],"2028-04-01")
        self.assertEqual(rows["HS-72"]["first_board"],"2028-04-11")
        self.assertEqual(rows["GV-86"]["first_board"],"2028-04-05")
        self.assertEqual(rows["KN-48"]["second_board"],"2028-04-11")
        self.assertEqual(rows["CR-54"]["on_time"],False)

    def test_authentic_other_pilot_or_rejection_does_not_certify_actual_register(self):
        a=issue({"week":"Alder"})
        for order in ({"week":"Linden"},{}):
            source=issue(order)["diagnose"]
            self.assertTrue(f.grade("diagnose",source,S)[0])
            self.assertFalse(f.grade_with_history("diagnose",source,S,a)[0])
        for key in f.WEEKS:
            changed=copy.deepcopy(a["diagnose"]);changed["returned_codes"][key]="unknown"
            self.assertFalse(f.grade_with_history("diagnose",changed,S,a)[0])
        changed=copy.deepcopy(a["diagnose"]);changed["friday_register"].pop(next(iter(changed["friday_register"])))
        self.assertFalse(f.grade_with_history("diagnose",changed,S,a)[0])

    def test_no_receipt_and_rejected_receipt_distinct(self):
        for invalid in (None,{},{"week":[]}):
            a=issue(invalid);source=a["diagnose"]
            self.assertEqual(source["friday_register"],{})
            self.assertEqual(set(source["returned_codes"].values()),{None})
            self.assertFalse(f.grade_with_history("diagnose",source,S,{})[0])
            self.assertTrue(f.grade_with_history("diagnose",source,S,a)[0])
            for act in ("transfer","exception"):self.assertFalse(f.grade(act,a[act],S)[0])
    def test_blind_stdio_without_or_with_actual_retained_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/"out"
            cmd=[sys.executable,"-B",str(ROOT/"episodes/parallel.py"),"--scenario","feedback",
                 "--split",S,"--arms","wiki","raw","none","--out",str(out),"--adapter-id","r06-offline-control",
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
