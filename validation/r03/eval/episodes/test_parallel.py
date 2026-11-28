"""Offline parity, checkpoint and donor tests for the parallel trajectory wrapper."""
import contextlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile
from io import BytesIO

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from episodes import parallel, readback, run


FIXTURE = '''
import json,sys
from pathlib import Path
p=json.load(sys.stdin)
if p["phase"]=="solve":
    (Path(p["work_dir"])/"answer.json").write_text("{}")
else:
    m=Path(p["memory_dir"])/"INDEX.md"
    old=m.read_text()
    m.write_text(old+Path(p["history_file"]).read_text()+"\\n")
print(json.dumps({"status":"ok","metrics":{"input_tokens":3,"output_tokens":2}}))
'''


def semantic_report(obj):
    if isinstance(obj, dict):
        return {k:semantic_report(v) for k,v in obj.items()
                if k not in ("grade_seconds","wall_seconds_known")}
    if isinstance(obj, list):
        return [semantic_report(v) for v in obj]
    return obj


def db_content(folder):
    def contents(blob):
        with zipfile.ZipFile(BytesIO(blob)) as z:
            return {p:z.read(p) for p in z.namelist()}
    with contextlib.closing(sqlite3.connect(folder/"ledger.sqlite3")) as db:
        stages = db.execute("SELECT task,arm,phase,ordinal,status,request,metrics,observation,snapshot "
                            "FROM stages ORDER BY task,arm,ordinal,phase")
        return {"stages":[(*row[:-1],contents(row[-1])) for row in stages],
                "outcomes": db.execute("SELECT project,arm,pos,event_id,status,answer,detail FROM outcomes "
                                       "ORDER BY project,arm,pos").fetchall(),
                "posts":db.execute("SELECT project,arm,pos,body FROM public_posts ORDER BY project,arm,pos").fetchall(),
                "config":db.execute("SELECT body FROM config").fetchone()}


class ParallelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.fixture = self.base/"fixture.py"
        self.fixture.write_text(FIXTURE)
        self.adapter = json.dumps([sys.executable, "-B", str(self.fixture)])

    def args(self, name, *extra):
        return ["--out", str(self.base/name), "--adapter-id", "offline-test",
                "--adapter-json", self.adapter, *extra]

    def test_full_parity_and_readback(self):
        started = time.monotonic()
        serial = run.execute(run.parse(self.args("serial")))
        serial_wall = time.monotonic()-started
        args = parallel.parse(self.args("parallel", "--jobs","9"))
        result = parallel.execute(args)
        self.assertEqual(semantic_report(serial),semantic_report(result))
        self.assertEqual(db_content(self.base/"serial"), db_content(self.base/"parallel"))
        state = json.loads((args.out/"parallel-status.json").read_text())
        self.assertTrue(state["complete"])
        self.assertEqual((state["graded"], state["assigned"], state["adapter_completed"]), (39,39,55))
        self.assertEqual(len(state["workers"]),9)
        self.assertTrue(all(w["exit_code"] == 0 for w in state["workers"].values()))
        saved = (args.out/"ledger.sqlite3.sha256").read_bytes()
        with patch.object(parallel, "worker", side_effect=AssertionError("unexpected replay")):
            self.assertEqual(parallel.execute(args),result)
        self.assertEqual((args.out/"ledger.sqlite3.sha256").read_bytes(),saved)
        cmd = ["--donor",str(args.out),"--scenario","feedback","--arm","wiki","--act","repeat",
               "--same-writer-id","offline-test","--solver-id","preserved-state-reader",
               "--adapter-json",self.adapter,"--out",str(self.base/"readback")]
        events = run.importlib.import_module("episodes.feedback").build("dev")
        cmd[cmd.index("repeat")] = [e["id"] for e in events if e["kind"]=="act"][1]
        replay = readback.execute(readback.parse(cmd))
        self.assertIn(replay["status"], ("pass","wrong"))
        self.assertEqual(replay["new_ingest_stages"],0)
        print(f"fixture serial={serial_wall:.3f}s parallel={state['last_attempt_wall_seconds']:.3f}s",flush=True)

    def test_worker_stop_and_safe_resume(self):
        args = parallel.parse(self.args("partial","--scenario","feedback","--arms","none","raw"))
        real = parallel.worker
        def stopped(out, job, args, cfg):
            if job[1]=="raw":
                return {"exit_code":137, "elapsed_seconds":0}
            return real(out,job,args,cfg)
        with patch.object(parallel, "worker", stopped):
            partial = parallel.execute(args)
        self.assertFalse(partial["all_arms_rankable"])
        self.assertFalse((args.out/"ledger.sqlite3.sha256").exists())
        before = (args.out/"workers/feedback/none/ledger.sqlite3").read_bytes()
        result = parallel.execute(args)
        self.assertTrue(result["all_arms_rankable"])
        self.assertEqual((args.out/"workers/feedback/none/ledger.sqlite3").read_bytes(),before)
        with self.assertRaisesRegex(ValueError, "configuration changed"):
            parallel.execute(parallel.parse(self.args("partial","--split","confirmation")))
        # An in-flight attempt from a previous process must remain unresolved, without a second send.
        args = parallel.parse(self.args("unresolved","--scenario","feedback","--arms","none"))
        def uncertain(out, job, args, cfg):
            acts = parallel.positions(run.importlib.import_module("episodes.feedback").build(args.split))
            with contextlib.closing(sqlite3.connect(out/"ledger.sqlite3")) as db:
                with db:
                    db.execute("INSERT INTO stages(task,arm,phase,ordinal,status,observation) VALUES(?,?,?,?,?,?)",
                               (*job,"solve",min(acts),"in_flight",'{"executor":"adapter"}'))
            return {"exit_code":137,"elapsed_seconds":0}
        with patch.object(parallel, "worker", uncertain):
            parallel.execute(args)
        result = parallel.execute(args)
        self.assertEqual(result["actions"][0]["status"],"unresolved")
        self.assertFalse((args.out/"ledger.sqlite3.sha256").exists())

    def test_held_out_cli_and_corrupt_input_refused(self):
        args = self.args("held","--split","confirmation","--jobs","2","--scenario","travel","--arms","none")
        proc = subprocess.run([sys.executable,"-B",parallel.__file__,*args],capture_output=True,text=True)
        self.assertEqual(proc.returncode,0,proc.stderr)
        folder = self.base/"held"
        shard = folder/"workers/travel/none/ledger.sqlite3"
        with contextlib.closing(sqlite3.connect(shard)) as db:
            with db:
                db.execute("DELETE FROM stages WHERE ordinal=(SELECT MIN(ordinal) FROM stages)")
        with self.assertRaisesRegex(ValueError,"checksum mismatch"):
            parallel.execute(parallel.parse(args))
        (shard.parent/"ledger.sqlite3.sha256").unlink()
        with self.assertRaisesRegex(ValueError,"unexpected or duplicate outcome"):
            parallel.execute(parallel.parse(args))

if __name__ == "__main__":
    unittest.main()
