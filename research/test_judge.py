"""Synthetic decision fixtures. No model, candidate artifacts, or evaluation data are used."""
import csv
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import judge


def report(label, total=1000, wrong=(), before="wrong"):
    projects = {}
    primary = every = index = 0
    for project, count in judge.FAMILIES.items():
        acts = []
        for j in range(count):
            event = ["before", "transfer", "exception", "diagnose"][j] if project == "feedback" else str(j)
            key = (project, event)
            grade = before if key == ("feedback", "before") else "wrong" if key in wrong else "pass"
            every += grade == "pass"
            primary += grade == "pass" and key != ("feedback", "before")
            stages = []
            for phase in ("ingest", "solve"):
                ident = f"{label}-{index}-{phase}"
                amount = total - 26 if index == 0 and phase == "solve" else 0
                receipt = dict(call_id=ident, response_id="r-" + ident, actual_model=judge.MODEL,
                               input_tokens=amount, output_tokens=1, cached_tokens=amount,
                               reasoning_tokens=1, upper_nanodollars=2)
                stages.append(dict(phase=phase, position=j*2 if phase == "ingest" else j*2+1,
                                   invocation="i-" + ident, receipts=[receipt]))
            act = dict(event=event, grade=grade, position=j*2+1, provisional_grade=grade, stages=stages)
            if key == ("feedback", "diagnose"):
                act.update(provisional_grade="wrong", grade_source="sealed same-arm history-aware checker",
                           receipt_source="verified sealed public_posts")
            acts.append(act)
            index += 1
        projects[project] = {"fingerprint": {"events": project + "-hash"}, "origin_kind": "fresh", "actions": acts}
    return {"split": "confirmation", "kind": "fresh-wave", "evaluation_manifest_sha256": "mock-seal",
            "model": judge.MODEL, "arm": "wiki", "primary": {"pass": primary},
            "all": {"pass": every}, "projects": projects, "cost": {"input_tokens": total-26, "output_tokens": 26,
                                                                "requests": 26, "upper_nanodollars": 52}}


def decide(candidate, reference=None, parent=None):
    docs = {"reference": reference if reference is not None else report("base"), "candidate": candidate}
    if parent is not None:
        docs["incumbent"] = parent
    return judge.decide(docs)


class JudgeTests(unittest.TestCase):
    def test_strict_token_boundary_and_pilot(self):
        at = decide(report("c", 300))
        self.assertTrue(at["primary_perfect"])
        self.assertFalse(at["goal_met"])
        self.assertFalse(at["all_13_perfect"])
        under = decide(report("c", 299, before="pass"))
        self.assertTrue(under["goal_met"])
        self.assertTrue(under["all_13_perfect"])
        self.assertEqual(under["conditions"]["candidate"]["total_tokens"], 299)
        self.assertEqual(under["conditions"]["candidate"]["cost"]["solve"]["cached_tokens_known"], 273)

    def test_accuracy_has_priority(self):
        r = decide(report("c", 1800), report("base", 1000, wrong={("continuous", "2")}))
        self.assertEqual(r["selected"], "candidate")
        self.assertFalse(r["goal_met"])
        cheap = decide(report("c", 50, wrong={("travel","4")}))
        self.assertEqual(cheap["selected"], "reference")
        self.assertFalse(cheap["goal_met"])

    def test_parent_tie_and_original_denominator(self):
        result = decide(report("c", 299), parent=report("parent", 299))
        self.assertEqual(result["selected"], "incumbent")
        self.assertEqual(result["original_wiki_tokens"], 1000)
        self.assertTrue(result["goal_met"])
        self.assertEqual(decide(report("c", 1000))["selected"], "reference")

    def test_events_match_by_project_and_version(self):
        c = report("c", 200)
        c["evaluation_manifest_sha256"] = "other"
        with self.assertRaisesRegex(ValueError, "versions"):
            decide(c)
        c = report("c", 200)
        c["projects"]["travel"]["actions"][0]["event"] = "unexpected"
        with self.assertRaisesRegex(ValueError, "paired"):
            decide(c)

    def test_missing_unknown_and_unpaid_answer(self):
        for defect in ("missing", "unknown", "unpaid"):
            c = report("c")
            a = c["projects"]["feedback"]["actions"]
            if defect == "missing":
                a.pop()
            elif defect == "unknown":
                a[0]["grade"] = "pending"
            else:
                a[0]["stages"][1]["receipts"].clear()
            with self.subTest(defect=defect), self.assertRaises(ValueError):
                decide(c)

    def test_absent_or_wrong_diagnostic_provenance(self):
        for field in ("grade_source", "receipt_source"):
            c = report("c")
            del c["projects"]["feedback"]["actions"][3][field]
            with self.assertRaisesRegex(ValueError, "diagnosis"):
                decide(c)

    def test_cross_arm_duplicate_and_invalid_token(self):
        c = report("c")
        c["projects"]["feedback"]["actions"][0]["stages"][1]["receipts"][0]["response_id"] = "r-base-4-solve"
        with self.assertRaisesRegex(ValueError, "two compared conditions"):
            decide(c)
        c = report("c")
        a = c["projects"]["feedback"]["actions"][0]["stages"][1]["receipts"][0]
        a["input_tokens"] = None
        with self.assertRaisesRegex(ValueError, "invalid input_tokens"):
            decide(c)

    def test_costs_and_provisional_export(self):
        c = report("c", 400)
        m = decide(c)
        diag = next(row for row in m["rows"] if row["condition"] == "candidate" and row["event"] == "diagnose")
        self.assertEqual((diag["provisional_grade"], diag["grade"]), ("wrong", "pass"))
        for phase in ("solve", "ingest"):
            self.assertEqual(m["conditions"]["candidate"]["cost"][phase]["requests"],13)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            judge.write_report(root,m)
            judge.write_report(root,m)
            with (root/"per-action.csv").open() as f:
                self.assertEqual(len(list(csv.DictReader(f))),26)
            self.assertEqual(json.loads((root/"decision.json").read_text())["candidate_tokens"],400)

    def test_partial_sends_and_unknown_total(self):
        with tempfile.TemporaryDirectory() as tmp:
            w = Path(tmp); (w/"freeze.json").write_text('{"split":"confirmation"}')
            target = w/"confirmation/workers/travel/wiki"
            target.mkdir(parents=True)
            with sqlite3.connect(target/"ledger.sqlite3") as db:
                db.execute("CREATE TABLE outcomes(arm,status)")
                db.executemany("INSERT INTO outcomes VALUES (?,?)",[("wiki","pass"),("raw","pass"),("wiki","wrong")])
            with sqlite3.connect(w/"receipts.sqlite3") as db:
                db.execute("CREATE TABLE proxy_calls(arm,status,input_tokens,output_tokens,upper_nanodollars)")
                db.executemany("INSERT INTO proxy_calls VALUES (?,?,?,?,?)",[("wiki","settled",110,2,7),("wiki","sent",None,None,None),("raw","settled",9876,12,3)])
            r=judge.progress(w)
            self.assertEqual(r["submitted_status"],{"pass":1,"wrong":1})
            self.assertEqual(r["request_status"],{"settled":1,"sent":1})
            self.assertEqual(r["known_settled"],{"covered_requests":1,"input_tokens":110,"output_tokens":2,"upper_nanodollars":7})
            self.assertIsNone(r["final_total_tokens"])

    def test_unverified_wave_never_decides(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"effective-summary.json"
            p.write_text(json.dumps(dict(report("x"),status="complete",transport="offline-fixture")))
            with self.assertRaisesRegex(ValueError,"provenance"):
                judge.verified(p,"candidate")


if __name__ == "__main__":
    unittest.main()
