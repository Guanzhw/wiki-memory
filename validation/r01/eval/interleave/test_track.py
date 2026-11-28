import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from track import PROBES, fixture, run, scenario, score_file


class InterleaveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def episode(self, probe="both", policy="targeted", **kw):
        folder = self.base / (probe + "-" + policy)
        result = run(folder, probe, policy, **kw)
        events = [json.loads(line) for line in (folder / "events.jsonl").read_text().splitlines()]
        return folder, result, events

    def test_all_fixture_probes_and_negative_controls(self):
        for probe in PROBES:
            for policy in ("targeted", "silent", "broadcast"):
                with self.subTest(probe=probe, policy=policy):
                    _, result, _ = self.episode(probe, policy)
                    self.assertEqual(result["status"], "scored")
                    relevant = probe in ("relevant", "both")
                    unrelated = probe in ("irrelevant", "both")
                    self.assertEqual(result["artifact_correct"], not (relevant and policy == "silent"))
                    self.assertEqual(result["a_read_current_routing"], relevant and policy != "silent")
                    self.assertEqual(result["notification_contract"], not (
                        (relevant and policy == "silent") or (unrelated and policy == "broadcast")))

    def test_sessions_share_real_backend_without_sharing_context(self):
        packets = {"A": [], "B": []}
        def record(packet):
            packets[packet["actor"]].append(packet)
            return fixture(packet)
        folder, result, events = self.episode(actor_a=record, actor_b=record)
        a, b = packets["A"], packets["B"]
        self.assertTrue(result["artifact_correct"])
        self.assertEqual(len({p["session"] for p in a}), 1)
        self.assertNotEqual(a[0]["session"], b[0]["session"])
        self.assertTrue(all(len({p["project"] for p in values}) == 1 for values in (a,b)))
        self.assertEqual(a[0]["project"], b[0]["project"])
        prev_tasks = [m["task"]["type"] for m in a[-1]["messages"] if m["role"] == "user"]
        self.assertEqual(prev_tasks, ["dispatch", "dispatch"])
        self.assertNotIn("b-maintenance", json.dumps(a))
        self.assertFalse(any(m.get("task", {}).get("type") == "maintenance" for m in a[-1]["messages"]))
        self.assertEqual([m["task"]["type"] for m in b[-1]["messages"] if m["role"] == "user"],
                         ["maintenance"])
        self.assertIn("09:30", (folder / "project/bulletin.md").read_text())
        a_notices = [e for e in events if e["actor"] == "A" and e["event"] == "notice_delivered"]
        self.assertEqual(len(a_notices), 1)
        b_routing_edits = [e["revision"] for e in events if e["actor"] == "B" and
                           e["event"] == "edited" and e["ref"] == "routing"]
        self.assertEqual(len(set(b_routing_edits)), 2)
        self.assertEqual(a_notices[0]["revision"], b_routing_edits[-1])
        notice_packet = a[a_notices[0]["request"] - 1]
        changed = [m["changed"] for m in notice_packet["messages"] if "changed" in m]
        self.assertEqual(changed, [[{"ref": "routing", "revision": b_routing_edits[-1]}]])
        final_desk = scenario(1, "both")[-1]["P-710"]
        self.assertNotIn(final_desk, json.dumps(notice_packet["messages"]))
        reads = [e for e in events if e["actor"] == "A" and e["event"] == "read_delivered"]
        self.assertEqual(len(reads), 2)
        self.assertNotEqual(reads[0]["revision"], reads[1]["revision"])
        self.assertLess(a_notices[0]["request"], reads[1]["request"])

    def test_artifact_and_telemetry_score_separately(self):
        folder, notified, _ = self.episode(actor_a=lambda p: fixture(p, reader="never"))
        self.assertTrue(notified["notification_contract"])
        self.assertFalse(notified["artifact_correct"])
        self.assertFalse(notified["a_read_current_routing"])
        _, silent, _ = self.episode(policy="silent", actor_a=lambda p: fixture(p, reader="always"))
        self.assertFalse(silent["notification_contract"])
        self.assertTrue(silent["artifact_correct"])
        self.assertTrue(silent["a_read_current_routing"])
        # Independent regrade uses only the saved deliverable and the work order.
        (folder / "events.jsonl").unlink()
        expected = scenario(1, "both")[-1]
        self.assertFalse(score_file(folder / "artifacts/a-continuation.json", expected))

    def test_unexercised_setup_is_missing_not_incorrect(self):
        def skip(packet):
            return {"op": "submit", "artifact": {}}
        _, result, _ = self.episode(actor_b=skip)
        self.assertEqual(result["status"], "setup_invalid")
        self.assertIsNone(result["artifact_correct"])

    def test_exploratory_reader_preserves_grade_and_uses_actual_read_set(self):
        def explore(packet):
            if not any(m["role"] == "assistant" for m in packet["messages"]):
                return {"op": "read", "ref": "bulletin"}
            return fixture(packet)
        for probe in PROBES:
            with self.subTest(probe=probe):
                _, result, _ = self.episode(probe=probe, actor_a=explore)
                self.assertEqual(result["status"], "scored")
                self.assertTrue(result["artifact_correct"])
                self.assertTrue(result["notification_contract"])
                self.assertIsNone(result["unseen_change_suppressed"])
                self.assertEqual("bulletin" in result["a_notices"], probe in ("irrelevant", "both"))

    def test_failed_adapter_does_not_claim_delivery(self):
        def fail_after_tool(packet):
            if any(m["role"] == "tool" for m in packet["messages"]):
                raise RuntimeError("fixture")
            return fixture(packet)
        _, result, events = self.episode(actor_a=fail_after_tool)
        self.assertEqual(result["status"], "error")
        self.assertIsNone(result["artifact_correct"])
        self.assertFalse(any(e["event"] == "read_delivered" for e in events))

    def test_public_cli_uses_external_stdio_and_fresh_sessions(self):
        script = str(Path(__file__).with_name("track.py").resolve())
        out = self.base / "external"
        output = subprocess.check_output([sys.executable, script, "run", "--out", str(out),
                 "--agent-json", json.dumps([sys.executable, script, "fixture-agent"])], text=True)
        result = json.loads(output)
        self.assertTrue(result["artifact_correct"])
        self.assertTrue(result["notification_contract"])
        self.assertEqual(result["requests"], {"A": 4, "B": 4})
        self.assertEqual(result, json.loads((out / "result.json").read_text()))

    def test_candidate_hook_via_real_cli(self):
        script = str(Path(__file__).with_name("track.py").resolve())
        module = self.base / "candidate.py"
        module.write_text("def my_rule(read, previous, delivered, current):\n    return []\n")
        out = self.base / "candidate"
        output = subprocess.check_output([sys.executable, script, "run", "--out", str(out),
                  "--policy-module", str(module) + ":my_rule"], text=True)
        result = json.loads(output)
        self.assertEqual(result["policy"], "my_rule")
        self.assertEqual(result["status"], "scored")
        self.assertFalse(result["artifact_correct"])
        self.assertFalse(result["notification_contract"])


if __name__ == "__main__":
    unittest.main()
