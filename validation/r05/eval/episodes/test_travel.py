import copy
import json
import unittest

if __package__:
    from . import travel
else:
    import travel


class GroupTravelProjectionTests(unittest.TestCase):
    def test_complete_rows_disjoint_cities_and_city_catalog(self):
        for split, group_id, city, counts in (("dev",17,"Atlanta",(39,11)),
                                               ("confirmation",34,"Phoenix",(24,16))):
            row, catalog = travel._load(split)
            self.assertEqual(row["id"], group_id)
            self.assertEqual(travel._city(row), city)
            self.assertEqual(tuple(len(catalog[k]) for k in ("Restaurants","Accommodations")), counts)
            all_events = travel.build(split)
            self.assertEqual([e["kind"] for e in all_events], ["observe"] + ["act"]*5)
            self.assertIn(json.dumps(row["base_person"], ensure_ascii=False),all_events[0]["text"])
            for i, event in enumerate(all_events[1:]):
                self.assertTrue(event["prompt"].startswith(row["questions"][i]+"\n"))
                self.assertEqual(set(event["inputs"]),{"catalog.json"})
                self.assertEqual(json.loads(event["inputs"]["catalog.json"]), {"city":city, **catalog})
                for later in row["questions"][i+1:]:
                    self.assertNotIn(later, json.dumps(event))
            # Many unrelated venues are retained in the same per-city catalogue.
            used = {d[k].removesuffix(", "+city) for guest in row["answers"] for d in guest for k in travel.SLOTS}
            self.assertGreater(sum(e["Name"] not in used for e in catalog["Restaurants"]), 5)

    def test_reference_projection_and_naive_controls(self):
        for split in ("dev","confirmation"):
            oracle = travel.controls("informed", split)
            self.assertTrue(all(travel.grade(k,a,split)[0] for k,a in oracle.items()))
            for k,a in travel.controls("base-copy", split).items():
                self.assertFalse(travel.grade(k,a,split)[0])
            errors = travel.diagnose(travel.controls("ignores-joins",split),split)
            self.assertEqual(errors["joins_to_actual_booking_wrong"], errors["explicit_joins_assigned"])
            base = travel.diagnose(travel.controls("base-copy",split),split)
            self.assertEqual(base["joins_whose_prior_booking_diverged_from_base"],0)

    def test_cross_person_uses_actual_submissions_including_non_reference(self):
        split = "dev"
        valid = travel.controls("informed", split)
        joins = travel.diagnose(valid,split)
        self.assertEqual(joins["joins_to_actual_booking_matched"], 5)
        changed = copy.deepcopy(valid)
        # Rebecca books a genuinely different restaurant. Jasmine follows it.
        changed["guest-01"]["days"][1]["dinner"]="The Krib"
        changed["guest-02"]["days"][1]["dinner"]="The Krib"
        self.assertFalse(travel.grade("guest-02",changed["guest-02"],split)[0])
        self.assertEqual(travel.diagnose(changed,split)["joins_to_actual_booking_matched"],5)
        del changed["guest-01"]
        stats=travel.diagnose(changed,split)
        self.assertEqual(stats["members_submitted_json"],4)
        self.assertEqual(stats["explicit_joins_assigned"],5)
        self.assertGreater(stats["joins_missing_either_slot"],0)

    def test_missing_garbage_and_equal_fictional_venue(self):
        for invalid in (None, [], {}, {"days":[]}, {"days":[1,None]}):
            self.assertFalse(travel.grade("guest-01",invalid,"dev")[0])
        changed = travel.controls("informed","dev")
        changed["guest-01"]["days"][1]["dinner"] = "Invented Club"
        changed["guest-02"]["days"][1]["dinner"] = "Invented Club"
        self.assertGreater(travel.diagnose(changed,"dev")["joins_to_actual_booking_wrong"],0)
        short = copy.deepcopy(changed["guest-03"]); short["days"].append(short["days"][0])
        self.assertFalse(travel.grade("guest-03", short,"dev")[0])

    def test_feedback_never_supplies_missing_reference(self):
        for split in ("dev","confirmation"):
            a=travel.controls("informed",split)
            for n in range(1,6):
                key=travel._guest_id(n)
                self.assertEqual(travel.feedback(key,a[key],split), travel.feedback(key,{},split))
                if n==5:
                    self.assertIsNone(travel.feedback(key,a[key],split))
                else:
                    self.assertNotIn(a[key]["days"][1]["lunch"],travel.feedback(key,{},split))

if __name__ == "__main__":
    unittest.main()
