"""Exercise the probe with the real CLI and a loopback fake, outside the formal output."""
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from test_study import Provider, Budget
import matched_probe as p


class ProbeTests(unittest.TestCase):
    def test_matched_fresh_readers_and_resume(self):
        with TemporaryDirectory() as temp:
            out=Path(temp)/"example"
            args=p.parser().parse_args(["--out",str(out),"--prepare"])
            provider=Provider();ctx=(provider,Budget())
            sh=p.command(args,ctx);self.assertTrue(sh["v1_reproduced"]);self.assertFalse(provider.seen)
            args.prepare=False
            result=p.command(args,ctx)
            self.assertEqual(result["route"],"loopback-fixture")
            self.assertEqual([s["slot"] for s in result["ordered_slots"]],["write-v1","write-v2","read-1-v1","read-1-v2","read-2-v2","read-2-v1"])
            self.assertEqual(result["by_condition"]["v1"]["ingest"]["requests"],0)
            self.assertEqual(result["by_condition"]["v2"]["ingest"]["model_sessions"],1)
            readers=[r for r in result["ordered_slots"] if r["phase"]=="solve"]
            for label in ("v1","v2"):
                arm=[r for r in readers if r["condition"]==label]
                self.assertEqual(len({r["input_memory_sha256"] for r in arm}),1)
                self.assertEqual([r["answer"] for r in arm],[{},{}])
                self.assertEqual([r["grade"] for r in arm],["wrong","wrong"])
            sends=len(provider.seen);args.resume=True
            self.assertEqual(p.command(args,ctx),result)
            self.assertEqual(len(provider.seen),sends)
            with sqlite3.connect(out/"read-1-v1/receipts.sqlite3") as db:
                db.execute("UPDATE proxy_calls SET actual_model='other'")
            with self.assertRaisesRegex(ValueError,"unverified provider"):
                p.command(args,ctx)
            self.assertEqual(len(provider.seen),sends)


    def test_interrupted_after_submit_resumes_at_first_unstarted_reader(self):
        from unittest.mock import patch
        with TemporaryDirectory() as temp:
            args=p.parser().parse_args(["--out",str(Path(temp)/"partial")])
            provider=Provider();ctx=(provider,Budget())
            original=p.stage
            def stop(slot,*rest):
                if slot.name=="read-1-v2":
                    raise KeyboardInterrupt
                return original(slot,*rest)
            with patch.object(p,"stage",side_effect=stop), self.assertRaises(KeyboardInterrupt):
                p.command(args,ctx)
            first_sends=len(provider.seen)
            self.assertGreater(first_sends,0)
            first=p.study.read(args.out/"read-1-v1/verified.json")
            args.resume=True
            finished=p.command(args,ctx)
            self.assertEqual(finished["ordered_slots"][2],first)
            self.assertEqual(len(provider.seen)-first_sends,6)

    def test_error_during_writer_preserves_unknown_send(self):
        import httpx
        class Failing(Provider):
            def infer(self,body,call):
                self.seen.append(body)
                return httpx.Response(503,json={"error":{"code":"service_unavailable"}})
        with TemporaryDirectory() as temp:
            args=p.parser().parse_args(["--out",str(Path(temp)/"interrupted")])
            provider=Failing();ctx=(provider,Budget())
            with self.assertRaisesRegex(RuntimeError,"checkpoint preserved"):
                p.command(args,ctx)
            self.assertEqual(len(provider.seen),1)
            args.resume=True
            with self.assertRaisesRegex(RuntimeError,"checkpoint preserved"):
                p.command(args,ctx)
            self.assertEqual(len(provider.seen),1)
            self.assertFalse((args.out/"matched.json").exists())


if __name__=="__main__":
    unittest.main()
