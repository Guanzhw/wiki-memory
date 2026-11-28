"""Offline R03 differential and native entry checks using only synthetic project material."""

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
from first import VIEW_CHARACTERS, opening, project

EARLY = ('Revision A · a paper specimen register.\n'
         '{"samples":[{"mark":"pine","load":"0.050 lb"},{"mark":"elm","load":null}]}\n'
         'An empty mass denotes a damaged label. The eastern tray was not inspected.')
LATE = 'A later independent inspection.\n{"inspector":"Talia","tray":"west","load":"28.00 g"}'
HUGE = "layout\n"+"indexer cells with violet ink\n"*180


def pack(phase,arm="wiki"):
    body={"protocol":"wiki-memory-eval/1","arm":arm,"phase":phase,"memory_dir":"memory",
          "work_dir":"work","index":"memory/INDEX.md","prompt":"File the requested item."}
    if phase=="ingest":
        body["history_file"]="session.txt"
    return body


def own(attachment):
    return json.dumps({"past_task":"File the receipt.","past_inputs":{"template":attachment},
                       "own_submission":{"filed":"pine"},"observed_feedback":"Filed only."})


def unpaid(*_):
    raise AssertionError("unexpected model")


def tree(folder):
    return {f.relative_to(folder).as_posix():f.read_bytes() for f in folder.rglob("*") if f.is_file()}


class FirstTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base=Path(temp.name)
        self.stage=self.new("candidate")

    def new(self,name):
        stage=self.base/name
        (stage/"memory").mkdir(parents=True)
        (stage/"work").mkdir()
        (stage/"memory/INDEX.md").write_text("# Project INDEX\n")
        return stage

    def ingest(self,text,stage=None,impl=None):
        stage=stage or self.stage
        (stage/"session.txt").write_bytes(text.encode())
        result=(impl or adapter).candidate(pack("ingest"),stage,stage/"proof",unpaid)
        self.assertEqual(result["metrics"],adapter.r03.r01.ZERO)

    def trace(self,impl,stage):
        def read(body,visible,spool):
            shelf=Stage(visible,"solve",visible/"audit")
            result=adapter.r03.r01.baseline.prepare(body,shelf),definitions("solve"),tree(visible/"memory"),tree(visible/"work")
            (spool/"native.json").write_text('{"phase":"solve","status":"ok"}')
            return result
        return impl.candidate(pack("solve"),stage,stage/"proof",read)

    def test_cold_preserves_all_source_bytes_order_links_and_distinct_sha(self):
        self.ingest(EARLY)
        self.ingest(LATE)
        mem=self.stage/"memory"
        result=project(mem,self.stage/"work","not shown")
        index,anchors=result
        self.assertIn(EARLY,index)
        self.assertIn(LATE,index)
        self.assertLess(index.index(EARLY),index.index(LATE))
        self.assertLessEqual(len(index),VIEW_CHARACTERS)
        self.assertEqual(len(anchors),2)
        for anchor,text in zip(anchors,(EARLY,LATE)):
            self.assertEqual((mem/anchor["source_path"]).read_bytes(),text.encode())
            self.assertEqual(anchor["excerpt_sha256"],adapter.shared.sha(text.encode()))
            self.assertIn(anchor["source_path"].removesuffix(".md"),index)

    def test_offer_budget_counts_links_and_all_sources_and_keeps_equality(self):
        self.ingest("x")
        overhead=len(opening(self.stage/"memory",self.stage/"work").text)-1
        for excess in (0,1):
            stage=self.new("limit"+str(excess))
            self.ingest("木"*(VIEW_CHARACTERS-overhead+excess),stage)
            answer=opening(stage/"memory",stage/"work")
            if excess:
                self.assertIsNone(answer)
            else:
                self.assertEqual(len(answer.text),VIEW_CHARACTERS)

    def test_existing_complete_material_overlap_and_own_action_fall_back(self):
        mem,work=self.stage/"memory",self.stage/"work"
        self.assertIsNone(project(mem,work,""))
        self.ingest(EARLY)
        self.assertIsNone(project(mem,work,"lead\n"+EARLY+"\nfooter"))
        (work/"unique-current-name").write_bytes(EARLY.encode())
        self.assertIsNone(project(mem,work,""))
        (work/"unique-current-name").unlink()
        self.ingest(own("small"))
        self.assertIsNone(project(mem,work,""))

    def test_qualified_real_stage_differs_only_in_root_index_from_independent_r03(self):
        other=self.new("incumbent")
        for stage,impl in ((self.stage,adapter),(other,adapter.r03)):
            self.ingest(EARLY,stage,impl)
            self.ingest(LATE,stage,impl)
            (stage/"work/fresh-private-name").write_text("CURRENT-NONCE-4300")
        before=tree(self.stage/"memory")
        actual=self.trace(adapter,self.stage)
        parent=self.trace(adapter.r03,other)
        self.assertEqual(actual[1],parent[1])
        self.assertEqual(actual[3],parent[3])
        self.assertEqual(set(actual[2]),set(parent[2]))
        self.assertEqual([k for k in actual[2] if actual[2][k]!=parent[2][k]],["INDEX.md"])
        old_index=parent[2]["INDEX.md"].decode()
        new_index=actual[2]["INDEX.md"].decode()
        self.assertEqual(parent[0].replace(old_index,new_index),actual[0])
        self.assertIn(EARLY,actual[0])
        self.assertIn(LATE,actual[0])
        self.assertNotIn("CURRENT-NONCE-4300",actual[0])
        self.assertNotIn("fresh-private-name",actual[0])
        receipt=json.loads((self.stage/"proof/native.json").read_bytes())
        self.assertEqual(receipt["first_wiki"]["prior_index_sha256"],adapter.shared.sha(old_index.encode()))
        self.assertEqual(receipt["evidence_wiki"]["rendered_index"],new_index)
        self.assertEqual(receipt["evidence_wiki"]["index_sha256"],adapter.shared.sha(new_index.encode()))
        self.assertEqual(tree(self.stage/"memory"),before)

    def test_parent_equivalence_for_both_regular_and_shared_large_branches(self):
        for shared in (False,True):
            candidate=self.new("child"+str(shared))
            incumbent=self.new("parent"+str(shared))
            for stage,impl in ((candidate,adapter),(incumbent,adapter.r03)):
                self.ingest(EARLY,stage,impl)
                self.ingest(own(HUGE if shared else "narrow"),stage,impl)
                (stage/"work/today").write_text(HUGE if shared else "new")
            a=self.trace(adapter,candidate)
            b=self.trace(adapter.r03,incumbent)
            self.assertEqual(a,b)
            proof=json.loads((candidate/"proof/native.json").read_bytes())
            ref=json.loads((incumbent/"proof/native.json").read_bytes())
            self.assertEqual(proof,ref)
            self.assertEqual(proof["adaptive_wiki"]["branch"],"shared_large_attachment" if shared else "r01")

    def test_post_submission_failure_preserves_native_bytes_and_failure(self):
        self.ingest(EARLY)
        frozen=tree(self.stage/"memory")
        body=' {"selected":true} \n'
        seen=[]
        def interrupted(p,stage,proof):
            Stage(stage,"solve",stage/"calls").call("ANSWER",{"content":body})
            seen.append((stage/"work/answer.json").stat().st_ino)
            (proof/"fixture.json").write_text('{"phase":"solve","status":"error"}')
            raise RuntimeError("fake after native submission")
        with self.assertRaisesRegex(RuntimeError,"fake after"):
            adapter.candidate(pack("solve"),self.stage,self.stage/"proof",interrupted)
        answer=self.stage/"work/answer.json"
        self.assertEqual((answer.read_bytes(),answer.stat().st_ino),(body.encode(),seen[0]))
        proof=json.loads((self.stage/"proof/fixture.json").read_bytes())
        self.assertEqual(proof["status"],"error")
        self.assertIn("first_wiki",proof)
        self.assertEqual(tree(self.stage/"memory"),frozen)
        self.assertFalse(list(self.stage.glob(".first-stage-*")))

    def test_real_cli_stdio_retrieves_original_and_work_and_submits(self):
        from governed_proxy import Handler, Relay
        from test_codex_adapter import Budget,OfflineProvider
        self.ingest(EARLY)
        (self.stage/"work/private-form").write_text("UNPUBLISHED-5528")
        source=next((self.stage/"memory/source-archive/originals").glob("*.md")).relative_to(self.stage/"memory").as_posix()
        body=' {"tag":"elm"}\n'
        fake=OfflineProvider([("read_file",{"area":"memory","path":source}),
                              ("read_file",{"area":"work","path":"private-form"}),
                              ("ANSWER",{"content":body}),None])
        host=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        host.auth=b"Bearer fixture"
        host.relay=Relay(self.base/"fake.sqlite",fake,Budget(),ZeroDivisionError)
        thread=Thread(target=host.serve_forever,daemon=True)
        thread.start()
        try:
            env={"PATH":os.defpath,"WIKI_EVAL_LOCAL_TOKEN":"fixture","WIKI_EVAL_PROXY_URL":f"http://127.0.0.1:{host.server_port}"}
            out=subprocess.run([sys.executable,"-B",adapter.__file__,"--evidence-dir",str(self.stage/"proof")],
                               cwd=self.stage,input=json.dumps(pack("solve")),text=True,capture_output=True,env=env,check=True)
        finally:
            host.shutdown()
            host.server_close()
            thread.join()
        self.assertEqual((self.stage/"work/answer.json").read_bytes(),body.encode())
        self.assertEqual(json.loads(out.stdout)["metrics"]["tool_calls"],3)
        first_input=json.dumps(fake.seen[0]["input"])
        self.assertNotIn("UNPUBLISHED-5528",first_input)
        self.assertNotIn("private-form",first_input)
        self.assertIn("eastern tray was not inspected",first_input)
        self.assertIn("UNPUBLISHED-5528",json.dumps(fake.seen[2]["input"]))
        receipt=next(r for p in (self.stage/"proof").glob("*.json") if (r:=json.loads(p.read_bytes())).get("phase")=="solve")
        self.assertEqual((receipt["model"],len(receipt["receipt_ids"])),("gpt-6-luna",4))
        self.assertEqual(receipt["first_wiki"]["sources"],1)

    def test_stdio_free_ingest_and_control_paths_match_parent(self):
        (self.stage/"session.txt").write_text(EARLY)
        proc=subprocess.run([sys.executable,"-B",adapter.__file__,"--evidence-dir",str(self.stage/"proof")],
                    cwd=self.stage,input=json.dumps(pack("ingest")),text=True,capture_output=True,env={"PATH":os.defpath},check=True)
        self.assertEqual(json.loads(proc.stdout)["metrics"],adapter.r03.r01.ZERO)
        receipt=json.loads(next((self.stage/"proof").glob("*.json")).read_bytes())
        self.assertEqual((receipt["executor"],receipt["receipt_ids"]),("source_archive",[]))
        for arm in ("none","raw"):
            body=pack("solve",arm)
            self.assertEqual(adapter.candidate(body,self.stage,self.stage/"proof",lambda b,r,s:(b is body,r,s)),
                             (True,self.stage,self.stage/"proof"))


if __name__=="__main__":
    unittest.main()
