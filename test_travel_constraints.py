from decimal import Decimal
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from research.travel_constraints import score, travel, VERSION


class TravelProperties(unittest.TestCase):
    def test_published_plans_satisfy_both_forms(self):
        for split in ("dev","confirmation"):
            with self.subTest(split=split):
                grades=score(travel.controls("informed",split),split)["grades"]
                self.assertEqual({g["status"] for g in grades.values()},{"pass"})

    def test_every_candidate_breakfast_matches_the_public_predicate(self):
        split="confirmation"
        plans=travel.controls("informed",split)
        _,catalog=travel._load(split)
        venues={r["Name"]:r for r in catalog["Restaurants"]}
        ref=venues[plans["guest-03"]["days"][2]["breakfast"]]
        accepted=[]
        for name,row in venues.items():
            with self.subTest(venue=name):
                plans["guest-05"]["days"][2]["breakfast"]=name
                valid=(bool(set(ref["Cuisines"].split(", ")) & set(row["Cuisines"].split(", ")))
                       and abs(Decimal(str(row["Aggregate Rating"]))-Decimal(str(ref["Aggregate Rating"])))<=Decimal("0.3")
                       and row["Average Cost"]<=ref["Average Cost"]-15)
                grade=score(plans,split)["grades"]["guest-05"]
                self.assertEqual(grade["status"]=="pass",valid)
                if valid: accepted.append(name)
        self.assertCountEqual(accepted,["Doughlicious","Spooky Sky"])
        # An unlisted venue is never accepted either.
        plans["guest-05"]["days"][2]["breakfast"]="Imaginary cafe"
        self.assertIn("day3.breakfast",score(plans,split)["grades"]["guest-05"]["invalid_slots"])

    def test_join_follows_actual_booking_and_missing_is_ungraded(self):
        plans=travel.controls("informed","confirmation")
        changed=plans["guest-01"]["days"][1]["dinner"]="Pizza Hut"
        plans["guest-02"]["days"][1]["dinner"]=changed
        self.assertNotIn("day2.dinner",score(plans,"confirmation")["grades"]["guest-02"]["invalid_slots"])
        del plans["guest-01"]
        grades=score(plans,"confirmation")["grades"]
        self.assertEqual(grades["guest-01"]["status"],"missing")
        self.assertIn("day2.dinner",grades["guest-02"]["invalid_slots"])

    def test_cli_scores_new_view_of_frozen_answers(self):
        plans=travel.controls("informed","confirmation")
        plans["guest-05"]["days"][2]["breakfast"]="Spooky Sky"
        self.assertFalse(travel.grade("guest-05",plans["guest-05"],"confirmation")[0])
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"answers.json";path.write_text(json.dumps(plans))
            result=json.loads(subprocess.check_output([sys.executable,"-B",str(Path(__file__).with_name("run_wave.py")),
                "grade-travel","--split","confirmation","--submissions",str(path)],cwd=tmp))
        self.assertEqual(result["version"],VERSION)
        self.assertEqual(result["grades"]["guest-05"]["status"],"pass")
