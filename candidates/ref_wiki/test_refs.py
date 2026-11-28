"""Synthetic byte, phase, and native-CLI regressions for repeated-input references."""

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
from refs import VIEW_CHARACTERS, digest, project

LARGE = 'column,"quoted"\r\n' + ''.join(f'行 {i}: "copper"\\mirror\r\n' for i in range(220))
SPECK = {"original_value":"different", "kept":None, "flag":False}


def pack(phase,arm="wiki"):
    p=dict(protocol="wiki-memory-eval/1",arm=arm,phase=phase,index="memory/INDEX.md",
           memory_dir="memory",work_dir="work",prompt="Reconcile the spindle archive.")
    if phase=="ingest":
        p["history_file"]="session.txt"
    return p


def envelope(ident, inputs):
    obj={"position":"東京","past_task":f"{ident} filed the spindle log.\nRetain original calibration.",
         "unusual":" past_inputs: ?? \\æ","own_submission":SPECK,"past_inputs":inputs,
         "observed_feedback":"Recorded only; result not confirmed."}
    return (json.dumps(obj,ensure_ascii=False,indent=3,separators=(","," : "))+"\n").encode()


def no_paid(*_):
    raise AssertionError("unexpected model")


def tree(p):
    return {f.relative_to(p).as_posix():f.read_bytes() for f in p.rglob("*") if f.is_file()}


class RefTests(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root=Path(td.name)
        self.stage=self.new_stage("candidate")
        self.memory,self.work=self.stage/"memory",self.stage/"work"

    def new_stage(self,n):
        path=self.root/n
        (path/"memory").mkdir(parents=True)
        (path/"work").mkdir()
        (path/"memory/INDEX.md").write_text("# Project INDEX\n")
        return path

    def ingest(self,raw,stage=None,engine=None):
        stage=stage or self.stage
        (stage/"session.txt").write_bytes(raw)
        out=(engine or adapter).candidate(pack("ingest"),stage,stage/"proofs",no_paid)
        self.assertEqual(out["metrics"],adapter.r01.ZERO)

    def test_changes_only_exact_json_string_spans_and_can_reverse_each_projected_byte(self):
        inputs={"tiny":'ordinary "text"', 'old/🌿':LARGE, "repeated":LARGE, "structured":SPECK}
        raw=envelope("R⇨",inputs)
        self.ingest(raw)
        (self.work/"unpublished-name").write_bytes(LARGE.encode())
        overlays,proof=project(self.memory,self.work)
        source,entry=next(iter(proof.items()))
        self.assertEqual(entry["original_sha256"],digest(raw))
        self.assertEqual(overlays[entry["original_path"]],raw)
        self.assertEqual((self.memory/source).read_bytes(),raw)
        self.assertEqual(len([k for k in overlays if k.startswith("source-archive/inputs/")]),1)
        self.assertEqual([c["name"] for c in entry["changes"]],['old/🌿',"repeated"])
        rendered=raw
        for ch in reversed(entry["changes"]):
            left,right=ch["start_byte"],ch["end_byte"]
            self.assertEqual(digest(raw[left:right]),ch["original_json_value_sha256"])
            self.assertEqual(json.loads(raw[left:right]),LARGE)
            self.assertEqual(overlays[ch["input_path"]],LARGE.encode())
            self.assertEqual(ch["input_sha256"],digest(LARGE.encode()))
            rendered=rendered[:left]+ch["replacement"].encode()+rendered[right:]
        self.assertEqual(rendered,overlays[source])
        self.assertEqual(digest(rendered),entry["reading_view_sha256"])
        original=json.loads(raw)
        view=json.loads(rendered)
        for change in entry["changes"]:
            self.assertIn("Reading view:",view["past_inputs"][change["name"]])
            self.assertIn(entry["original_path"],view["past_inputs"][change["name"]])
            view["past_inputs"][change["name"]]=json.loads(overlays[entry["original_path"]])["past_inputs"][change["name"]]
        self.assertEqual(view,original)
        self.assertNotIn(b"unpublished-name",rendered)

    def test_size_equality_distinct_source_and_ambiguous_inputs_are_not_reuse(self):
        self.ingest(envelope("one",{"first":LARGE,"second":LARGE,"short":"x"*VIEW_CHARACTERS}))
        (self.work/"w").write_bytes(("x"*VIEW_CHARACTERS).encode())
        self.assertEqual(project(self.memory,self.work),({},{}))
        (self.work/"w").write_bytes((LARGE+"!").encode())
        self.assertEqual(project(self.memory,self.work),({},{}))
        malformed=('{"past_task":"ambiguous", "past_inputs":{"dup":'+json.dumps(LARGE,ensure_ascii=False)
                   +',"dup":"other"},"own_submission":null}').encode()
        self.ingest(malformed)
        self.assertEqual(project(self.memory,self.work),({},{}))
        self.ingest(envelope("two",{"renamed":LARGE}))
        files,p=project(self.memory,self.work)
        self.assertEqual(len(p),2)
        self.assertTrue(all(c["distinct_prior_sources"]==[1,3] and not c["matches_current_bytes"]
                            for meta in p.values() for c in meta["changes"]))
        self.assertFalse(any(digest(malformed) in k for k in files))

    def test_matching_standalone_prior_source_can_prove_reuse_but_its_own_body_is_never_edited(self):
        self.ingest(LARGE.encode())
        self.ingest(envelope("sampler",{"former":LARGE}))
        files,p=project(self.memory,self.work)
        self.assertEqual(len(p),1)
        self.assertEqual(next(iter(p.values()))["changes"][0]["distinct_prior_sources"],[1,2])
        self.assertFalse(any(k.startswith("source-archive/originals/000001-") for k in files))

    def collect(self,engine,stage):
        def trace(body,where,receipts):
            st=Stage(where,"solve",where/"ops")
            result=adapter.r01.baseline.prepare(body,st),definitions("solve"),tree(where/"memory"),tree(where/"work"),st.call("search_memory",{"query":"calibration"})
            (receipts/"fake.json").write_text('{"phase":"solve","status":"ok"}')
            return result
        if engine is adapter:
            return engine.candidate(pack("solve"),stage,stage/"proofs",trace)
        return engine.candidate(pack("solve"),stage,stage/"proofs",lambda b,s:trace(b,stage,s))

    def test_untriggered_visible_tree_and_requests_exactly_match_native_r01(self):
        other=self.new_stage("r01")
        for stage,impl in ((self.stage,adapter),(other,adapter.r01)):
            self.ingest(b"A spindle note with a new calibration.",stage,impl)
            self.ingest(envelope("one",{"past":LARGE}),stage,impl)
            (stage/"work/new").write_bytes((LARGE+"!").encode())
        frozen=tree(self.memory)
        self.assertEqual(self.collect(adapter,self.stage),self.collect(adapter.r01,other))
        proof=json.loads((self.stage/"proofs/fake.json").read_bytes())
        reference=json.loads((other/"proofs/fake.json").read_bytes())
        self.assertEqual(proof["evidence_wiki"],reference["evidence_wiki"])
        self.assertEqual(proof["ref_wiki"]["branch"],"r01")
        self.assertEqual(tree(self.memory),frozen)

    def test_matched_path_preserves_native_r01_entire_first_prompt_and_other_files(self):
        other=self.new_stage("r01")
        for stage,impl in ((self.stage,adapter),(other,adapter.r01)):
            self.ingest(b"Calibration standards for the spindle.",stage,impl)
            self.ingest(envelope("two",{"code":"small","doc":LARGE}),stage,impl)
            (stage/"work/private-new-name").write_bytes(LARGE.encode())
        old=tree(self.memory)
        result=self.collect(adapter,self.stage)
        ref=self.collect(adapter.r01,other)
        self.assertEqual(result[:2],ref[:2])
        self.assertEqual(result[3],ref[3])
        overlays,records=project(self.memory,self.work)
        self.assertEqual(result[2],{**ref[2],**overlays})
        actual=json.loads((self.stage/"proofs/fake.json").read_bytes())
        reference=json.loads((other/"proofs/fake.json").read_bytes())
        self.assertEqual(actual["evidence_wiki"],reference["evidence_wiki"])
        self.assertEqual(actual["ref_wiki"]["records"],records)
        self.assertEqual(tree(self.memory),old)
        (self.work/"private-new-name").write_text("changed input")
        self.assertNotIn("source-archive/inputs/",str(self.collect(adapter,self.stage)[2].keys()))

    def test_native_file_delivery_error_stays_error_and_does_not_replay(self):
        self.ingest(envelope("one",{"old":LARGE}))
        (self.work/"ref").write_bytes(LARGE.encode())
        initial=tree(self.memory)
        content=' { "new": false }\n'
        inode=[]
        def failed(p,stage,spool):
            Stage(stage,"solve",stage/"log").call("ANSWER",{"content":content})
            inode.append((stage/"work/answer.json").stat().st_ino)
            (spool/"failed.json").write_text('{"phase":"solve","status":"error"}')
            raise RuntimeError("fixture-after-submission")
        with self.assertRaisesRegex(RuntimeError,"fixture-after-submission"):
            adapter.candidate(pack("solve"),self.stage,self.stage/"proofs",failed)
        payload=self.work/"answer.json"
        self.assertEqual(payload.stat().st_ino,inode[0])
        self.assertEqual(payload.read_bytes(),content.encode())
        self.assertEqual(tree(self.memory),initial)
        self.assertFalse(list(self.stage.glob(".refs-stage-*")))
        self.assertEqual(json.loads((self.stage/"proofs/failed.json").read_bytes())["status"],"error")
        with self.assertRaises(FileExistsError):
            adapter.candidate(pack("solve"),self.stage,self.stage/"proofs",no_paid)

    def test_real_stdio_codex_cli_can_open_replacement_and_whole_original_then_submit(self):
        from governed_proxy import Handler, Relay
        from test_codex_adapter import Budget, OfflineProvider
        self.ingest(envelope("Iris",{"doc":LARGE}))
        (self.work/"current-ref").write_bytes(LARGE.encode())
        (self.work/"current-private-name").write_text("NEVER-EARLY-7710")
        _,data=project(self.memory,self.work)
        src,rec=next(iter(data.items()))
        target=rec["changes"][0]["input_path"]
        content='{"chosen":"violet"}\n'
        calls=[("read_file",{"area":"work","path":"current-private-name"}),
               ("read_file",{"area":"memory","path":src}),
               ("read_file",{"area":"memory","path":target}),
               ("read_file",{"area":"memory","path":rec["original_path"]}),
               ("ANSWER",{"content":content}),None]
        provider=OfflineProvider(calls)
        host=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        host.relay=Relay(self.root/"fake.sqlite",provider,Budget(),ZeroDivisionError)
        host.auth=b"Bearer fixture"
        t=Thread(target=host.serve_forever,daemon=True)
        t.start()
        try:
            out=subprocess.run([sys.executable,"-B",adapter.__file__,"--evidence-dir",str(self.stage/"proofs")],
                               cwd=self.stage,input=json.dumps(pack("solve")),capture_output=True,text=True,check=True,
                               env={"PATH":os.defpath,"WIKI_EVAL_PROXY_URL":f"http://127.0.0.1:{host.server_port}",
                                    "WIKI_EVAL_LOCAL_TOKEN":"fixture"})
        finally:
            host.shutdown()
            host.server_close()
            t.join()
        self.assertEqual((self.work/"answer.json").read_bytes(),content.encode())
        self.assertEqual(json.loads(out.stdout)["metrics"]["tool_calls"],5)
        initial=json.dumps(provider.seen[0]["input"])
        self.assertNotIn("NEVER-EARLY-7710",initial)
        self.assertNotIn("current-private-name",initial)
        self.assertIn("NEVER-EARLY-7710",json.dumps(provider.seen[1]["input"]))
        self.assertIn("Reading view:",json.dumps(provider.seen[2]["input"]))
        self.assertIn("219:",json.dumps(provider.seen[3]["input"]))
        proof=next(p for f in (self.stage/"proofs").glob("*.json") if (p:=json.loads(f.read_bytes())).get("phase")=="solve")
        self.assertEqual((proof["model"],len(proof["receipt_ids"])),("gpt-6-luna",6))
        self.assertEqual(proof["ref_wiki"]["persisted_before_sha256"],proof["ref_wiki"]["persisted_after_sha256"])

    def test_unmodified_control_and_local_ingest_real_entry(self):
        raw=envelope("Eve",{"doc":"small"})
        (self.stage/"session.txt").write_bytes(raw)
        result=subprocess.run([sys.executable,"-B",adapter.__file__,"--evidence-dir",str(self.stage/"proofs")],
                              cwd=self.stage,input=json.dumps(pack("ingest")),capture_output=True,text=True,
                              env={"PATH":os.defpath},check=True)
        self.assertEqual(json.loads(result.stdout)["metrics"],adapter.r01.ZERO)
        proof=json.loads(next((self.stage/"proofs").glob("*.json")).read_bytes())
        self.assertEqual((proof["executor"],proof["history_sha256"],proof["receipt_ids"]),("source_archive",digest(raw),[]))
        for arm in ("raw","none"):
            p=pack("solve",arm)
            self.assertEqual(adapter.candidate(p,self.stage,self.stage/"proofs",lambda body,r,s:(body is p,r,s)),(True,self.stage,self.stage/"proofs"))


if __name__=="__main__":
    unittest.main()
