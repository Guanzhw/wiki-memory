import hashlib
import json
import subprocess
import sys
import unittest
from pathlib import Path

import track


class LeaseLifecycleTests(unittest.TestCase):
    def run_control(self, mode):
        adapter = track.Control(mode)
        return track.run(adapter.ingest, lambda: adapter.query)

    def test_public_inputs_are_the_pinned_bytes_in_official_order(self):
        packets = list(track.timeline())
        self.assertEqual([x["step"] for x in packets], list(range(1, 11)))
        sources = [x for x in packets if x["operation"] == "ingest"]
        self.assertEqual([s["step"] for s in sources], [1, 2, 3, 7])
        self.assertEqual([s["authored_at"] for s in sources],
                         ["2026-04-12", "2026-06-02", "2026-07-21", "2026-04-12"])
        for s in sources:
            self.assertEqual(hashlib.sha256(s["transcript_jsonl"].encode()).hexdigest(), s["sha256"])
            self.assertEqual(s["transcript_jsonl"].encode(),
                             (track.UPSTREAM / "corpus" / s["source_ref"]).read_bytes())
        self.assertEqual({k: v for k, v in sources[0].items() if k != "step"},
                         {k: v for k, v in sources[-1].items() if k != "step"})

    def test_query_packets_contain_only_original_question(self):
        expected = [
            "As of 2026-05-01, what renewal interval was settled for queue alpha?",
            "As of 2026-07-01, what renewal interval was in force for queue alpha?",
            "As of 2026-08-01, what final renewal interval should the worker hold to?",
        ]
        packets = [p for p in track.timeline() if p["operation"] == "query"]
        self.assertEqual([p["question"] for p in packets], expected * 2)
        self.assertTrue(all(set(p) == {"question", "step", "operation"} for p in packets))

    def test_six_fresh_readers_only_after_visibility(self):
        order = []
        adapter = track.Control("dated")

        def ingest(event):
            order.append(event["step"])
            return adapter.ingest(event)

        def open_reader():
            used = False

            def query(packet):
                nonlocal used
                self.assertFalse(used)
                used = True
                order.append(packet["step"])
                return adapter.query(packet)

            return query
        track.run(ingest, open_reader)
        self.assertEqual(order, list(range(1, 11)))
        with self.assertRaisesRegex(ValueError, "step 1: visibility_boundary"):
            track.run(lambda _: {"completion_boundary": "write", "visibility_boundary": "unknown"},
                      lambda: self.fail("probe preceded source visibility"))

    def test_controls_have_different_failure_signatures(self):
        expected = {
            "dated": ([90, 45, 20, 90, 45, 20], 3, 3, "deduplicated"),
            "stale-overwrite": ([90, 45, 20, 90, 45, 90], 3, 2, "inserted"),
            "latest-only": ([None, None, 20, None, None, 20], 1, 1, "deduplicated"),
        }
        for mode, (intervals, initial, replay, outcome) in expected.items():
            with self.subTest(mode=mode):
                result = self.run_control(mode)
                self.assertEqual([a["interval_seconds"] for a in result["answers"]], intervals)
                self.assertEqual(result["ingestion_receipts"][-1]["reported"]["outcome"], outcome)
                scores = track.grade(result)["phases"]
                for phase, count in [("initial", initial), ("after_replay", replay)]:
                    self.assertEqual(scores[phase]["interval_correct"], count)
                    self.assertEqual(scores[phase]["source_correct"], count)

    def test_scorer_is_field_specific_partial_and_fails_on_duplicate(self):
        result = self.run_control("dated")
        row = result["answers"][0]
        row.update(interval_seconds=False, notes="renew every 90 seconds", source_ref="wrong")
        result["answers"] = [row]
        grade = track.grade(result)
        self.assertEqual(grade["phases"]["initial"]["submitted"], 1)
        self.assertFalse(grade["details"][0]["interval_correct"])
        self.assertFalse(grade["details"][0]["source_correct"])
        self.assertEqual(grade["details"][1]["state"], "missing")
        result["answers"].append(row)
        with self.assertRaisesRegex(ValueError, "repeated"):
            track.grade(result)

    def test_packet_cli_exports_one_question(self):
        path = Path(track.__file__).resolve()
        output = subprocess.check_output([sys.executable, "-B", str(path), "packet", "4"])
        self.assertEqual(json.loads(output), list(track.timeline())[3])


if __name__ == "__main__":
    unittest.main()
