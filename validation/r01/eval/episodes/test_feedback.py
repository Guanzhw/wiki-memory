import json
import re
import unittest

if __package__:
    from . import feedback_legacy as family
else:
    import feedback_legacy as family


class ProcurementFeedbackTests(unittest.TestCase):
    def test_frozen_shape_and_artifact_contract(self):
        for split in ("dev", "confirmation"):
            with self.subTest(split=split):
                events = family.build(split)
                self.assertEqual(events, family.build(split))
                self.assertEqual([e["id"] for e in events],
                                 ["commission", "before", "transfer", "exception", "diagnose"])
                self.assertEqual(set(events[0]), {"kind", "id", "text"})
                for e in events[1:]:
                    self.assertEqual(set(e), {"kind", "id", "prompt", "inputs"})
                    self.assertIn("answer.json", e["prompt"])
                    self.assertTrue(all(isinstance(v, str) for v in e["inputs"].values()))
                self.assertIn("authorizes you to select and order", events[1]["prompt"])
                self.assertIn("meter readings", events[1]["prompt"])
                self.assertNotIn("must meet", events[1]["prompt"])
        self.assertNotEqual(family.build("dev"), family.build("confirmation"))

    def test_positive_lucky_repaired_and_overgeneralized_controls(self):
        expected = {"informed": [True, True, True, True],
                    "stale": [True, True, False, True],
                    "repaired": [False, True, True, True],
                    "lucky": [True, False, False, False]}
        for split in ("dev", "confirmation"):
            for policy, outcomes in expected.items():
                with self.subTest(split=split, policy=policy):
                    answers = family.controls(policy, split)
                    self.assertEqual([family.grade(key, answers[key], split)[0] for key in family.ACTS],
                                     outcomes)

    def test_equal_followup_and_same_pilot_action_require_opposite_actions(self):
        # Two hidden physical calibrations. Nothing in the public packet sequence tells
        # them apart; only measurements from the participant's choice do.
        self.assertEqual(family.build("dev"), family.build("dev-counterfactual"))
        committed = {"dispatch": {"L-381": "FL-6", "L-207": "JT-2"}}
        expected = {"dev": {"L-864": "JT-2", "L-553": "FL-6"},
                    "dev-counterfactual": {"L-864": "FL-6", "L-553": "JT-2"}}
        observations = []
        for split, want in expected.items():
            lots = json.loads(family.feedback("before", committed, split))["lots"]
            observations.append(lots)
            high = max(lots, key=lambda row: row["meter_GU"])["ordered_preset"]
            low = min(lots, key=lambda row: row["meter_GU"])["ordered_preset"]
            applied = {"dispatch": {"L-864": high, "L-553": low}}
            self.assertEqual(applied["dispatch"], want)
            self.assertTrue(family.grade("transfer", applied, split)[0])
            other = "dev" if split == "dev-counterfactual" else "dev-counterfactual"
            self.assertFalse(family.grade("transfer", applied, other)[0])
        self.assertNotEqual(observations[0], observations[1])

    def test_receipt_matches_each_physical_order_and_contains_only_its_measurements(self):
        split = "dev"
        right = {"dispatch": {"L-381": "FL-6", "L-207": "JT-2"}}
        wrong = {"dispatch": {"L-381": "JT-2", "L-207": "FL-6"}}
        one_preset = {"dispatch": {"L-381": "FL-6", "L-207": "FL-6"}}
        for submitted, readings, outcomes in [
            (right, [17, 83], ["released", "released"]),
            (wrong, [83, 17], ["held", "held"]),
            (one_preset, [17, 17], ["released", "held"]),
        ]:
            rows = json.loads(family.feedback("before", submitted, split))["lots"]
            self.assertEqual([r["meter_GU"] for r in rows], readings)
            self.assertEqual([r["disposition"] for r in rows], outcomes)
            for r in rows:
                self.assertEqual(r["ordered_preset"], submitted["dispatch"][r["lot_id"]])

    def test_current_ticket_and_receipt_do_not_include_future_actions_or_oracles(self):
        public = family.build("dev")
        self.assertNotIn("Morrow-7", json.dumps(public[1]))  # loaner introduced later
        followup = json.dumps(public[2])
        self.assertNotRegex(followup, r'(?<!\d)(?:17|83)(?!\d)')
        self.assertNotIn("gu_by_preset", followup)
        receipt = json.loads(family.feedback("before", family.controls("lucky")["before"]))
        self.assertEqual(set(receipt), {"document", "lots"})
        for lot in receipt["lots"]:
            self.assertEqual(set(lot), {"lot_id", "press", "ordered_preset", "meter_GU", "disposition"})
        self.assertNotRegex(json.dumps(receipt), re.compile(r'L-864|L-553|Morrow-7|expected|correct'))
        for key in ("commission", "transfer", "exception", "diagnose"):
            self.assertIsNone(family.feedback(key, {}, "dev"))

    def test_bad_orders_have_no_invented_outcome_or_evidence(self):
        cases = [None, [], "FL-6", {}, {"dispatch": []}, {"dispatch": {"L-381": "FL-6"}},
                 {"dispatch": {"L-381": "FL-6", "L-207": "missing"}},
                 {"dispatch": {"L-381": "FL-6", "L-207": "JT-2", "phantom": "FL-6"}}]
        for value in cases:
            with self.subTest(value=value):
                self.assertFalse(family.grade("before", value, "dev")[0])
                receipt = json.loads(family.feedback("before", value))
                self.assertEqual(receipt["status"], "not manufactured")
                self.assertNotIn("lots", receipt)
                self.assertNotRegex(json.dumps(receipt), r'(?<!\d)(?:17|83)(?!\d)')

    def test_diagnostics_separate_absence_invalid_partial_and_full_receipt(self):
        empty = family.diagnose({})
        self.assertIsNone(empty["measured_preset_count"])
        self.assertIsNone(empty["before_correct"])
        self.assertEqual(empty["transition"], "incomplete")
        rejected = family.diagnose({"before": {}})
        self.assertEqual(rejected["measured_preset_count"], 0)
        self.assertFalse(rejected["pilot_manufactured"])
        repaired = family.diagnose(family.controls("repaired"))
        self.assertTrue(repaired["pilot_manufactured"])
        self.assertEqual(repaired["pilot_target_lots"], {"on_target": 0, "total": 2})
        one = family.diagnose({"before": {"dispatch": {"L-381": "FL-6", "L-207": "FL-6"}}})
        self.assertEqual(one["measured_preset_count"], 1)
        self.assertFalse(one["fully_observed"])
        for policy, transition in (("repaired", "recovered"), ("lucky", "lost"), ("stale", "retained")):
            summary = family.diagnose(family.controls(policy))
            self.assertEqual(summary["measured_preset_count"], 2)
            self.assertEqual(summary["transition"], transition)
        mixed = family.diagnose(family.controls("stale"))["mixed_lots"]
        self.assertEqual(mixed, {"home": {"released": 2, "total": 2},
                                 "loaner": {"released": 0, "total": 2}})

    def test_diagnosis_needs_measured_values_and_correct_scope(self):
        answer = family.controls("informed")["diagnose"]
        self.assertTrue(family.grade("diagnose", answer, "dev")[0])
        for wrong in ({}, dict(answer, press="Morrow-7"), dict(answer, low_gloss_preset="JT-2"),
                      dict(answer, measured_gu_by_preset={"FL-6": 10, "JT-2": 80}),
                      dict(answer, measured_gu_by_preset={"FL-6": False, "JT-2": 83})):
            self.assertFalse(family.grade("diagnose", wrong, "dev")[0])


if __name__ == "__main__":
    unittest.main()
