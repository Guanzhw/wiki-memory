"""Compare complete agent-visible stages against independently prepared R01 and R02 archives."""

from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Thread
import unittest

import adapter
from codex_tools import Stage, definitions

HEAVY = "serial,colour\r\n" + "".join(f"swatch-{i},violet\r\n" for i in range(350))
SMALL = {"frames":[{"port":"L","reading":12},{"port":"R","reading":21}]}
EXTERNAL = "Earlier colour standards were revised from rust to violet."
VISITS = [
    EXTERNAL.encode(),
    json.dumps({"past_task":"Pack the colour samples.", "past_inputs":{"grid.txt":HEAVY,"meter":SMALL},
                "own_submission":{"selected":"R"}, "observed_feedback":"The probe returned 21."}).encode()
]


def packet(phase, arm="wiki"):
    body = {"protocol":"wiki-memory-eval/1","phase":phase,"arm":arm,"work_dir":"work","memory_dir":"memory",
            "index":"memory/INDEX.md","prompt":"Reconcile the colour samples."}
    if phase=="ingest":
        body["history_file"]="session.txt"
    return body


def snapshot(folder):
    return {f.relative_to(folder).as_posix(): f.read_bytes() for f in folder.rglob("*") if f.is_file()}


def no_paid(*args):
    raise AssertionError("local ingest should have no model")


def trace(stage, body, receipts):
    api = Stage(stage, "solve", stage/"tools")
    visible = {}
    for area in ("work","memory"):
        listing = api.call("list_files",{"area":area})
        visible[area] = {name:api.call("read_file",{"area":area,"path":name}) for name in json.loads(listing)}
    seen = (adapter.r01.baseline.prepare(body,api), definitions("solve"), visible, snapshot(stage/"memory"),
            api.call("search_memory",{"query":"violet"}),api.call("search_memory",{"query":"returned"}))
    (receipts/"native.json").write_text('{"phase":"solve","status":"ok"}')
    return seen


class SelectiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.actual = self.stage("actual")

    def stage(self, name):
        stage = self.root/name
        (stage/"memory").mkdir(parents=True)
        (stage/"work").mkdir()
        (stage/"memory/INDEX.md").write_text("# Project INDEX\n")
        return stage

    def ingest(self, impl, stage, source):
        (stage/"session.txt").write_bytes(source)
        response = impl.candidate(packet("ingest"),stage,stage/"proofs",no_paid)
        self.assertEqual(response["metrics"],adapter.r01.ZERO)

    def history(self, impl, stage, extra=()):
        for source in VISITS + list(extra):
            self.ingest(impl,stage,source)

    def capture(self, impl, stage, material):
        (stage/"work/unknown-current-name").write_bytes(material.encode())
        (stage/"work/private-form").write_text("CURRENT-ONLY-WORK-862")
        if impl is adapter:
            return impl.candidate(packet("solve"),stage,stage/"proofs",lambda p,s,r:trace(s,p,r))
        return impl.candidate(packet("solve"),stage,stage/"proofs",lambda p,r:trace(stage,p,r))

    def compare(self, ref, current):
        other = self.stage("reference")
        self.history(adapter,self.actual)
        self.history(ref,other)
        before = snapshot(self.actual/"memory")
        expected = self.capture(ref,other,current)
        actual = self.capture(adapter,self.actual,current)
        self.assertEqual(actual,expected)
        self.assertEqual(snapshot(self.actual/"memory"),before)
        proof = json.loads((self.actual/"proofs/native.json").read_bytes())
        expected_proof = json.loads((other/"proofs/native.json").read_bytes())
        self.assertEqual({k:v for k,v in proof.items() if k!="selective_wiki"},expected_proof)
        branch = proof["selective_wiki"]
        self.assertEqual(branch["persisted_before_sha256"],branch["persisted_after_sha256"])
        self.assertNotIn("CURRENT-ONLY-WORK-862",actual[0])
        self.assertNotIn("unknown-current-name",actual[0])
        return branch,actual

    def test_default_branch_is_exact_independent_r01(self):
        branch,record = self.compare(adapter.r01,HEAVY+" ")
        self.assertEqual((branch["branch"],branch["matched"]),("r01",{}))
        self.assertNotIn("briefs/history.md",record[2]["memory"])

    def test_reuse_branch_is_exact_independent_r02(self):
        branch,record = self.compare(adapter.r02,HEAVY)
        self.assertEqual(branch["branch"],"r02")
        self.assertTrue(branch["matched"][adapter.sha(HEAVY.encode())]["also_current"])
        self.assertIn("briefs/history.md",record[2]["memory"])
        self.assertIn("briefs/D2.md",record[2]["memory"])  # R02 also materializes the small earlier file.
        self.assertIn("The probe returned 21.",record[0])

    def test_historical_reuse_without_current_match_and_previous_source_dedup(self):
        repeated = json.dumps({"past_task":"File a copper sample.","past_inputs":{"renamed":HEAVY},
                               "own_submission":"copper"}).encode()
        independent = self.stage("reference")
        for stage, impl in ((self.actual,adapter),(independent,adapter.r02)):
            self.history(impl,stage,[repeated,repeated])
        actual=self.capture(adapter,self.actual,"unrelated current material")
        self.assertEqual(actual,self.capture(adapter.r02,independent,"unrelated current material"))
        proof=json.loads((self.actual/"proofs/native.json").read_bytes())
        hit=proof["selective_wiki"]["matched"][adapter.sha(HEAVY.encode())]
        self.assertEqual((hit["distinct_sources"],hit["also_current"]),([2,3],False))
        self.assertEqual(len(list((self.actual/"memory/source-archive/originals").iterdir())),3)

    def test_scoped_stages_can_return_to_incumbent_after_file_change(self):
        self.history(adapter,self.actual)
        before=snapshot(self.actual/"memory")
        self.assertIn("briefs/history.md",self.capture(adapter,self.actual,HEAVY)[2]["memory"])
        self.assertNotIn("briefs/history.md",self.capture(adapter,self.actual,"unrelated")[2]["memory"])
        self.assertEqual(snapshot(self.actual/"memory"),before)
        self.assertFalse(list(self.actual.glob(".selective-stage-*")))

    def test_native_delivery_failure_remains_failed_and_preserves_artifact(self):
        self.history(adapter,self.actual)
        original=snapshot(self.actual/"memory")
        work=self.actual/"work"
        (work/"alternate-name").write_bytes(HEAVY.encode())
        payload=' { "samples" : [2, 3] }\n'
        inodes=[]
        def fails_after_filing(body,stage,proof):
            Stage(stage,"solve",stage/"tools").call("ANSWER",{"content":payload})
            inodes.append((stage/"work/answer.json").stat().st_ino)
            (proof/"native.json").write_text('{"phase":"solve","status":"error","error_code":"fake"}')
            raise RuntimeError("offline post-ANSWER failure")
        with self.assertRaisesRegex(RuntimeError,"post-ANSWER"):
            adapter.candidate(packet("solve"),self.actual,self.actual/"proofs",fails_after_filing)
        self.assertEqual((work/"answer.json").stat().st_ino,inodes[0])
        self.assertEqual((work/"answer.json").read_bytes(),payload.encode())
        proof=json.loads((self.actual/"proofs/native.json").read_bytes())
        self.assertEqual(proof["status"],"error")
        self.assertEqual(snapshot(self.actual/"memory"),original)
        self.assertFalse(list(self.actual.glob(".selective-stage-*")))
        with self.assertRaises(FileExistsError):
            adapter.candidate(packet("solve"),self.actual,self.actual/"proofs",no_paid)

    def test_stdio_ingest_control_passthrough_and_zero_model_proof(self):
        stage=self.actual
        (stage/"session.txt").write_bytes(VISITS[-1])
        reply=subprocess.run([sys.executable,"-B",adapter.__file__,"--evidence-dir",str(stage/"proofs")],
                             input=json.dumps(packet("ingest")),cwd=stage,text=True,capture_output=True,
                             env={"PATH":os.defpath},check=True)
        self.assertEqual(json.loads(reply.stdout)["metrics"],adapter.r01.ZERO)
        proof=json.loads(next((stage/"proofs").glob("*.json")).read_bytes())
        self.assertEqual((proof["executor"],proof["history_sha256"],proof["receipt_ids"]),
                         ("source_archive",adapter.sha(VISITS[-1]),[]))
        for arm in ("raw","none"):
            p=packet("solve",arm)
            self.assertEqual(adapter.candidate(p,stage,stage/"proofs",lambda b,s,d:(b is p,s,d)),(True,stage,stage/"proofs"))

    def test_real_stdio_adapter_codex_mcp_and_governed_loopback(self):
        from governed_proxy import Handler, Relay
        from test_codex_adapter import Budget, OfflineProvider
        self.history(adapter,self.actual)
        work=self.actual/"work"
        (work/"current-only-name").write_text("CURRENT-ONLY-NONCE-14")
        (work/"renamed").write_bytes(HEAVY.encode())
        payload='{ "choice" : 2 }\n'
        provider=OfflineProvider([("read_file",{"area":"work","path":"current-only-name"}),
                                  ("read_file",{"area":"memory","path":"[[briefs/history]]"}),
                                  ("ANSWER",{"content":payload}),None])
        host=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        host.relay=Relay(self.root/"fake.sqlite",provider,Budget(),ZeroDivisionError)
        host.auth=b"Bearer fixture"
        thread=Thread(target=host.serve_forever,daemon=True)
        thread.start()
        try:
            env={"PATH":os.defpath,"WIKI_EVAL_PROXY_URL":f"http://127.0.0.1:{host.server_port}",
                 "WIKI_EVAL_LOCAL_TOKEN":"fixture"}
            reply=subprocess.run([sys.executable,"-B",adapter.__file__,"--evidence-dir",str(self.actual/"proofs")],
                                 input=json.dumps(packet("solve")),cwd=self.actual,text=True,capture_output=True,env=env,check=True)
        finally:
            host.shutdown()
            host.server_close()
            thread.join()
        self.assertEqual(json.loads(reply.stdout)["metrics"]["tool_calls"],3)
        self.assertEqual((work/"answer.json").read_bytes(),payload.encode())
        first=json.dumps(provider.seen[0]["input"])
        self.assertNotIn("CURRENT-ONLY-NONCE-14",first)
        self.assertNotIn("current-only-name",first)
        self.assertIn("CURRENT-ONLY-NONCE-14",json.dumps(provider.seen[1]["input"]))
        proof=next(p for f in (self.actual/"proofs").glob("*.json") if (p:=json.loads(f.read_bytes()))["phase"]=="solve")
        self.assertEqual((proof["model"],len(proof["receipt_ids"]),proof["selective_wiki"]["branch"]),("gpt-6-luna",4,"r02"))


if __name__ == "__main__":
    unittest.main()
