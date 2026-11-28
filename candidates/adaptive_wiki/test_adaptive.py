"""Synthetic offline checks on the actual stage entry and native submission path."""

from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

import adapter
from adaptive import Book, inventory, reused, sha
from codex_tools import Stage

BIG = "folio,shade\r\n" + "".join(f"{i},vermillion\r\n" for i in range(460))
PAIR = '{"swatches":[{"left":"ochre","right":"teal"},{"left":"violet","right":"mint"}]}'
METER = {"positions":{"left":12,"right":19}}


def packet(phase,arm="wiki"):
    p = dict(protocol="wiki-memory-eval/1",phase=phase,arm=arm,index="memory/INDEX.md",
             memory_dir="memory",work_dir="work",prompt="Reconcile the swatches.")
    if phase == "ingest":
        p["history_file"] = "session.txt"
    return p


def own(inputs, submitted="teal", feedback=None):
    env = {"past_task":"Match the swatches.", "past_inputs":inputs,"own_submission":{"filed":submitted}}
    if feedback is not None:
        env["observed_feedback"] = feedback
    return json.dumps(env,ensure_ascii=False).encode()


def tree(area):
    return {f.relative_to(area).as_posix():f.read_bytes() for f in sorted(area.rglob("*")) if f.is_file()}


class AdaptiveTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.base = Path(td.name)
        self.root = self.base/"stage"
        self.memory, self.work, self.proofs = self.root/"memory", self.root/"work", self.base/"proof"
        self.memory.mkdir(parents=True)
        self.work.mkdir()
        (self.memory/"INDEX.md").write_bytes(b"# Project INDEX\n")

    def ingest(self, data):
        if isinstance(data,str):
            data = data.encode()
        (self.root/"session.txt").write_bytes(data)
        out = adapter.candidate(packet("ingest"),self.root,self.proofs,lambda *_:self.fail("model ingest"))
        self.assertEqual(out["metrics"],adapter.r01.ZERO)

    def scenario(self):
        self.ingest("The paper stencil is a circle.")
        self.ingest(own({"long.csv":BIG,"two-swatches.json":PAIR},feedback=METER))
        self.ingest(own({"renamed.csv":BIG},submitted="ochre"))
        (self.work/"current-ref.csv").write_bytes(BIG.encode())
        (self.work/"fresh-form").write_text("CURRENT-NONCE-4930")

    def solve_proof(self):
        return next(x for p in self.proofs.glob("*.json") if (x:=json.loads(p.read_bytes())).get("phase")=="solve")

    def test_exact_gate_distinct_origins_and_strict_prior_view_size(self):
        limit=adapter.r01.retrieval.VIEW_CHARACTERS
        self.ingest(own({"mine":"雪"*limit}))
        (self.work/"new").write_text("雪"*limit)
        self.assertFalse(reused(Book(self.memory),self.work))
        larger="雪"*(limit+1)
        self.ingest(own({"double":larger,"same-again":larger}))
        (self.work/"new").write_text(larger+"!")
        self.assertFalse(reused(Book(self.memory),self.work))
        (self.work/"new").write_text(larger)
        key=sha(larger.encode())
        self.assertEqual(reused(Book(self.memory),self.work),{key:dict(characters=limit+1,distinct_sources=[2],also_current=True)})
        (self.work/"new").unlink()
        self.ingest(own({"shifted-name":larger},"mint"))
        self.assertEqual(reused(Book(self.memory),self.work)[key]["distinct_sources"],[2,3])

    def test_same_large_independent_source_and_historical_file_match(self):
        self.ingest(BIG)
        self.ingest(own({"paper.csv":BIG}))
        self.assertEqual(reused(Book(self.memory),self.work)[sha(BIG.encode())]["distinct_sources"],[1,2])
        def reader(p,stage,spool):
            m=stage/"memory"
            self.assertIn("[[briefs/D1]]",(m/"briefs/S1.md").read_text())
            self.assertEqual((m/"briefs/data"/(sha(BIG.encode())+".txt")).read_bytes(),BIG.encode())
            (spool/"native.json").write_text('{"phase":"solve","status":"ok"}')
            return "ok"
        self.assertEqual(adapter.candidate(packet("solve"),self.root,self.proofs,reader),"ok")

    def test_stdio_ingest_zero_receipt_and_controls_passthrough(self):
        raw=own({"small":"hello"},feedback="the reading was 11")
        (self.root/"session.txt").write_bytes(raw)
        p=subprocess.run([sys.executable,"-B",str(Path(adapter.__file__).resolve()),"--evidence-dir",str(self.proofs)],
                         cwd=self.root,input=json.dumps(packet("ingest")),text=True,capture_output=True,
                         env={"PATH":os.defpath},check=True)
        self.assertEqual(json.loads(p.stdout)["metrics"],adapter.r01.ZERO)
        evidence=json.loads(next(self.proofs.glob("*.json")).read_bytes())
        self.assertEqual((evidence["executor"],evidence["history_sha256"],evidence["receipt_ids"]),("source_archive",sha(raw),[]))
        self.assertEqual(next((self.memory/"source-archive/originals").iterdir()).read_bytes(),raw)
        self.assertFalse((self.memory/"briefs").exists())
        pkt=packet("solve","raw")
        self.assertEqual(adapter.candidate(pkt,self.root,self.proofs,lambda p,c,d:(p is pkt,c,d)),(True,self.root,self.proofs))

    def test_untriggered_entire_tool_surface_equals_frozen_r01(self):
        self.ingest("A copper swatch was observed.")
        self.ingest(own({"sheet.csv":BIG},feedback="teal originally selected"))
        (self.work/"sheet").write_bytes((BIG+"!").encode())
        other=self.base/"reference"
        shutil.copytree(self.root,other)
        before=tree(self.memory)
        def observe(root,spool):
            s=Stage(root,"solve",root/"tools")
            listed=json.loads(s.call("list_files",{"area":"memory"}))
            result=(listed,s.call("list_files",{"area":"work"}),s.call("search_memory",{"query":"swatch"}),
                    [s.call("read_file",{"area":"memory","path":name}) for name in listed],s.index().read_bytes())
            (spool/"native.json").write_text('{"phase":"solve","status":"ok"}')
            return result
        expected=adapter.r01.candidate(packet("solve"),other,self.base/"ref-proofs",lambda p,s:observe(other,s))
        def run(p,stage,spool):
            self.assertEqual(stage,self.root)
            return observe(stage,spool)
        self.assertEqual(expected,adapter.candidate(packet("solve"),self.root,self.proofs,run))
        self.assertEqual(tree(self.memory),before)
        proof=self.solve_proof()
        self.assertEqual(proof["evidence_wiki"],json.loads((self.base/"ref-proofs/native.json").read_bytes())["evidence_wiki"])
        self.assertEqual(proof["adaptive_wiki"]["branch"],"r01")
        self.assertEqual(proof["adaptive_wiki"]["persisted_after_sha256"],inventory(self.memory))

    def test_compact_ack_binds_named_inputs_filing_and_external_feedback(self):
        self.scenario()
        before=tree(self.memory)
        body='{ "arbitrary" : "raw whitespace" }\n'
        inodes=[]
        def reader(p,stage,spool):
            self.assertNotEqual(stage,self.root)
            self.assertEqual(tree(self.memory),before)
            m=stage/"memory"
            self.assertEqual((m/"INDEX.md").read_bytes(),(m/adapter.r01.PROJECT_INDEX).read_bytes())
            pg=(m/"briefs/S2.md").read_text()
            for needle in (PAIR,'{"filed":"teal"}','{"positions":{"left":12,"right":19}}',"two-swatches.json","[[briefs/D1]]","Verbatim source"):
                self.assertIn(needle,pg)
            self.assertNotIn("459,vermillion",pg)
            self.assertIn("No external feedback was recorded",(m/"briefs/S3.md").read_text())
            self.assertEqual(list((m/"briefs/data").iterdir())[0].read_bytes(),BIG.encode())
            self.assertEqual(tree(m/"source-archive/originals"),tree(self.memory/"source-archive/originals"))
            self.assertNotIn("CURRENT-NONCE-4930",(m/"INDEX.md").read_text())
            self.assertNotIn("fresh-form",(m/"INDEX.md").read_text())
            Stage(stage,"solve",stage/"tools").call("ANSWER",{"content":body})
            inodes.append((stage/"work/answer.json").stat().st_ino)
            (spool/"native.json").write_text('{"phase":"solve","status":"ok"}')
            return "native-success"
        self.assertEqual(adapter.candidate(packet("solve"),self.root,self.proofs,reader),"native-success")
        actual=self.work/"answer.json"
        self.assertEqual(actual.read_bytes(),body.encode())
        self.assertEqual(actual.stat().st_ino,inodes[0])
        self.assertEqual(tree(self.memory),before)
        self.assertEqual(list(self.root.glob(".adaptive-stage-*")),[])
        proof=self.solve_proof()["adaptive_wiki"]
        self.assertEqual(proof["branch"],"shared_large_attachment")
        self.assertEqual(proof["persisted_before_sha256"],proof["persisted_after_sha256"])
        self.assertEqual(proof["delivered_sha256"],sha(body.encode()))

    def test_failure_preserves_actual_native_answer_only_if_already_filed(self):
        self.scenario()
        frozen=inventory(self.memory)
        for filed in (False,True):
            with self.subTest(filed=filed):
                def fail(p,stage,spool):
                    if filed:
                        Stage(stage,"solve",stage/"tools").call("ANSWER",{"content":" 42 "})
                    (spool/"error.json").write_text('{"phase":"solve","status":"error","error_code":"fake"}')
                    raise RuntimeError("fixture termination")
                with self.assertRaisesRegex(RuntimeError,"fixture termination"):
                    adapter.candidate(packet("solve"),self.root,self.proofs,fail)
                self.assertEqual((self.work/"answer.json").exists(),filed)
                self.assertEqual(self.solve_proof()["status"],"error")
                self.assertEqual(inventory(self.memory),frozen)
                self.assertEqual(list(self.root.glob(".adaptive-stage-*")),[])
        self.assertEqual((self.work/"answer.json").read_text()," 42 ")
        with self.assertRaises(FileExistsError):
            adapter.candidate(packet("solve"),self.root,self.proofs,lambda *_:self.fail("repeated submission"))
        self.assertEqual((self.work/"answer.json").read_text()," 42 ")

    def test_orphan_and_delivery_conflict_cannot_overwrite_or_look_successful(self):
        self.scenario()
        orphan=self.root/".adaptive-stage-interrupted"
        orphan.mkdir()
        with self.assertRaisesRegex(RuntimeError,"interrupted"):
            adapter.candidate(packet("solve"),self.root,self.proofs,lambda *_:self.fail("duplicate send"))
        orphan.rmdir()
        def competing_handoff(p,stage,spool):
            Stage(stage,"solve",stage/"tools").call("ANSWER",{"content":"1234"})
            (self.work/"answer.json").write_text("different")
            (spool/"native.json").write_text('{"phase":"solve","status":"ok"}')
        with self.assertRaises(FileExistsError):
            adapter.candidate(packet("solve"),self.root,self.proofs,competing_handoff)
        proof=self.solve_proof()
        self.assertEqual((proof["native_status"],proof["status"]),("ok","error"))
        self.assertEqual((self.work/"answer.json").read_text(),"different")
        self.assertEqual((self.proofs/proof["adaptive_wiki"]["pending_artifact"]).read_text(),"1234")
        self.assertFalse(list(self.root.glob(".adaptive-stage-*")))

    def test_next_session_reverts_from_compact_to_r01_with_same_archive(self):
        self.ingest(own({"former":BIG},feedback="teal was observed"))
        (self.work/"sheet").write_bytes(BIG.encode())
        seen=[]
        def list_visible(p,stage,spool):
            seen.append("briefs/S1.md" in tree(stage/"memory"))
            (spool/"native.json").write_text('{"phase":"solve","status":"ok"}')
        before=tree(self.memory)
        adapter.candidate(packet("solve"),self.root,self.proofs,list_visible)
        (self.work/"sheet").write_text("an unrelated packet")
        adapter.candidate(packet("solve"),self.root,self.proofs,list_visible)
        self.assertEqual(seen,[True,False])
        self.assertEqual(tree(self.memory),before)

    def test_real_cli_loopback_reads_submission_source_and_submits_exact_bytes(self):
        from governed_proxy import Handler, Relay
        from test_codex_adapter import Budget, OfflineProvider
        self.scenario()
        original=inventory(self.memory)
        body='{"paper":"mint"}'
        provider=OfflineProvider([("read_file",{"area":"work","path":"fresh-form"}),
                                  ("read_file",{"area":"memory","path":"[[briefs/S2]]"}),
                                  ("ANSWER",{"content":body}),None])
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        server.relay=Relay(self.base/"fake.sqlite",provider,Budget(),ZeroDivisionError)
        server.auth=b"Bearer fixture"
        thread=Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            with patch.dict(os.environ,{"WIKI_EVAL_PROXY_URL":f"http://127.0.0.1:{server.server_port}",
                                        "WIKI_EVAL_LOCAL_TOKEN":"fixture"}):
                reply=adapter.run(packet("solve"),self.root,self.proofs)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
        self.assertEqual(reply["metrics"]["tool_calls"],3)
        first=json.dumps(provider.seen[0]["input"])
        self.assertNotIn("fresh-form",first)
        self.assertNotIn("CURRENT-NONCE-4930",first)
        self.assertIn("CURRENT-NONCE-4930",json.dumps(provider.seen[1]["input"]))
        self.assertIn("two-swatches.json",str(provider.seen[2]["input"]))
        self.assertEqual((self.work/"answer.json").read_bytes(),body.encode())
        proof=self.solve_proof()
        self.assertEqual(proof["model"],"gpt-6-luna")
        self.assertEqual(len(proof["receipt_ids"]),4)
        self.assertEqual(inventory(self.memory),original)
        self.assertEqual(proof["adaptive_wiki"]["persisted_before_sha256"],original)


if __name__=="__main__":
    unittest.main()
