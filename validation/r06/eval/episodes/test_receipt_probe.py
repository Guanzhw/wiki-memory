import unittest
from episodes import feedback, receipt_probe


class ReceiptProbeTests(unittest.TestCase):
    def test_same_public_work_different_public_receipts(self):
        first = {"dispatch": {"L-381": "FL-6", "L-207": "JT-2"}}
        a = receipt_probe.followup("original", first)
        b = receipt_probe.followup("alternate", first)
        self.assertEqual(a["task"], b["task"])
        self.assertNotEqual(a["project_sources"][1].pop("receipt"), b["project_sources"][1].pop("receipt"))
        self.assertEqual(a, b)

    def test_one_answer_cannot_pass_both_worlds(self):
        first = feedback.controls("informed", "dev")["before"]
        submission = feedback.controls("informed", "dev")["transfer"]
        score = receipt_probe.evaluate(first, {"original": submission, "alternate": submission})
        self.assertFalse(score["paired_success"])
        self.assertTrue(score["results"]["original"]["followup_pass"])
        self.assertFalse(score["results"]["alternate"]["followup_pass"])
