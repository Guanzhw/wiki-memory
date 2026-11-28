"""Offline synthetic fixtures. No model, benchmark dataset, working credentials, or network needed."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import adapter
from adapter import retrieval
from codex_tools import Stage


def packet(phase,arm="wiki"):
    p={"protocol":"wiki-memory-eval/1","arm":arm,"phase":phase,"memory_dir":"memory","work_dir":"work",
       "index":"memory/INDEX.md","prompt":"Locate the spindle calibration and its measured values."}
    if phase=="ingest":
        p["history_file"]="session.txt"
    return p


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.memory,self.work,self.proof=[self.root/d for d in ("memory","work","proof")]
        self.memory.mkdir()
        self.work.mkdir()
        self.index=self.memory/"INDEX.md"
        self.index.write_bytes(b"# Project INDEX\n")

    def ingest(self,data):
        raw=data if isinstance(data,bytes) else data.encode()
        (self.root/"session.txt").write_bytes(raw)
        result=adapter.candidate(packet("ingest"),self.root,self.proof,lambda *_:self.fail("model in ingest"))
        self.assertEqual(result["metrics"],adapter.ZERO)

    def test_all_ingests_verbatim_deduplicate_and_no_maintenance_calls(self):
        materials=[b"Independent notes\r\nTie the apricot ribbon.  \r\n",
                   json.dumps({"past_task":"Write a card.","past_inputs":{},"own_submission":{"ink":"teal"},
                               "observed_feedback":"The ink dried quickly."}).encode()]
        for raw in (*materials, materials[0]):
            self.ingest(raw)
        records=[json.loads(p.read_bytes()) for p in self.proof.glob("*.json")]
        self.assertEqual(len(records),3)
        self.assertTrue(all(r["executor"]=="source_archive" and r["receipt_ids"]==[] and
                            r["model"] is None for r in records))
        disk={p.read_bytes() for p in (self.memory/retrieval.RECORDS).glob("*.md")}
        self.assertEqual(disk,set(materials))
        self.assertEqual(sum(r["source_wiki"]["created"] for r in records),2)

    def test_inconsistent_observations_and_quantitative_entity_remain_grounded(self):
        self.ingest("Spindle maintenance\n\nFor axle J5 the spindle gauge measured 16 mm in March.")
        self.ingest("Spindle maintenance\n\nFor axle J5 the spindle gauge measured 23 mm in May.")
        text,anchors=retrieval.render(self.memory,"Which spindle gauge observation applies to axle J5?",self.work)
        for term in ("16 mm","23 mm","March","May","axle J5"):
            self.assertIn(term,text)
        self.assertEqual(len({a["source_path"] for a in anchors}),2)
        self.assertEqual(len({a["excerpt_sha256"] for a in anchors}),len(anchors))
        self.assertTrue(all((self.memory/a["source_path"]).is_file() for a in anchors))

    def test_nested_receipt_and_csv_retain_source_path_entity_and_actions(self):
        data={"entry":"Atelier", "record":json.dumps({"entries":[{"device":"RW-9","reading":76,
                                                                  "unit":"Lux","badge":"Giraffe"}]}),
              "paper.csv":"batch,finish,reading\nRX-4,polished,29\nRT-6,matte,37\n"}
        self.ingest(json.dumps(data))
        text,anchors=retrieval.render(self.memory,"Find Giraffe's reading and RX-4's polish measurement.",self.work)
        for term in ("RW-9","76","Lux","Giraffe","RX-4","polished","29"):
            self.assertIn(term,text)
        self.assertTrue(any("#json" in a["locator"] for a in anchors))
        self.assertTrue(any(":row2" in a["locator"] for a in anchors))

    def test_work_changes_ranking_without_injecting_work_or_its_name(self):
        for i in range(18):
            self.ingest(f"# Notebook {i}\nNeutral entry.\n\nThe badge AX-{i} accompanied sample {i+1}.")
        work=self.work/"query-only-symbol-DO-NOT-ECHO.txt"
        work.write_text("Only AX-3 is under review; nonce PURPLE-FEATHER-109.")
        text,anchors=retrieval.render(self.memory,"Check the badge.",self.work)
        self.assertIn("AX-3",text)
        for secret in ("PURPLE-FEATHER-109","query-only-symbol","Only AX-3 is under review"):
            self.assertNotIn(secret,text)
        work.write_text("AX-6")
        alternate,_=retrieval.render(self.memory,"Check the badge.",self.work)
        self.assertNotEqual(text,alternate)
        (self.work/"identical.txt").write_text("The badge AX-6 accompanied sample 7.")
        visible,_=retrieval.render(self.memory,"Which badge AX-6?",self.work)
        self.assertNotIn("The badge AX-6 accompanied sample 7.",visible)
        for a in anchors:
            self.assertTrue((self.memory/a["source_path"]).exists())

    def test_native_read_path_restoration_and_proof(self):
        self.ingest("A spindle observation. The spindle ran with a copper wedge.")
        original=self.index.read_bytes()
        p=packet("solve")
        def fixture(payload,spool):
            self.assertIs(payload,p)
            self.assertEqual((self.work/"private-looking.txt").read_text(),"WHOLE NEW INPUT QQQ")
            stage=Stage(self.root,"solve",self.root/"tools.jsonl")
            visible=stage.call("read_file",{"area":"memory","path":"INDEX.md"})
            self.assertIn("copper wedge",visible)
            self.assertNotIn("WHOLE NEW INPUT QQQ",visible)
            link=next(line for line in visible.splitlines() if line.startswith("[["))
            self.assertIn("spindle",stage.call("read_file",{"area":"memory","path":link}))
            stage.call("ANSWER",{"content":'{"item":"wedge"}'})
            (spool/"provider_stage.json").write_text('{"stage":"provider_stage","model":"fixture","receipt_ids":["fixture-1"]}')
            return {"status":"ok","metrics":{"input_tokens":31,"output_tokens":5}}
        (self.work/"private-looking.txt").write_text("WHOLE NEW INPUT QQQ")
        out=adapter.candidate(p,self.root,self.proof,fixture)
        self.assertEqual(out["metrics"],{"input_tokens":31,"output_tokens":5})
        self.assertEqual(self.index.read_bytes(),original)
        self.assertEqual(json.loads((self.work/"answer.json").read_bytes()),{"item":"wedge"})
        proof=json.loads((self.proof/"provider_stage.json").read_bytes())
        self.assertEqual(proof["receipt_ids"],["fixture-1"])
        view=proof["evidence_wiki"]
        self.assertEqual(view["index_sha256"],hashlib.sha256(view["rendered_index"].encode()).hexdigest())

    def test_failed_reader_restores_original_and_never_replays(self):
        self.ingest("Spindle repair notes.")
        original=self.index.read_bytes()
        calls=[]
        def fail(*args):
            calls.append(True)
            raise RuntimeError("fixture")
        with self.assertRaises(RuntimeError):
            adapter.candidate(packet("solve"),self.root,self.proof,fail)
        self.assertEqual(self.index.read_bytes(),original)
        self.assertEqual(len(calls),1)

    def test_empty_project_and_other_arms_are_neutral(self):
        text,anchors=retrieval.render(self.memory,"Something",self.work)
        self.assertEqual(anchors,[])
        self.assertNotIn("source-archive",text)
        p=packet("solve","raw")
        with patch.object(adapter.baseline,"run",return_value="original Codex") as frozen:
            with patch.dict(os.environ,{"WIKI_EVAL_PROXY_URL":"fixture","WIKI_EVAL_LOCAL_TOKEN":"dummy"}):
                self.assertEqual(adapter.run(p,self.root,self.proof),"original Codex")
            frozen.assert_called_once_with(p,self.root,"fixture","dummy",evidence=self.proof)

    def test_real_codex_cli_hides_work_until_native_read_and_keeps_real_protocol(self):
        from http.server import ThreadingHTTPServer
        from threading import Thread
        from governed_proxy import Handler, Relay
        from test_codex_adapter import OfflineProvider, Budget
        self.ingest("Spindle calibration\n\nA blue gauge matched the spindle on shelf Cedar.")
        (self.work/"current-sheet.txt").write_text("NEW-SHADE-9412")
        provider=OfflineProvider([("read_file",{"area":"work","path":"current-sheet.txt"}),
                                  ("ANSWER",{"content":'{"sample":"cedar"}'}),None])
        host=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        host.relay=Relay(self.root/"local.sqlite",provider,Budget(),ZeroDivisionError)
        host.auth=b"Bearer fixture"
        thread=Thread(target=host.serve_forever,daemon=True); thread.start()
        try:
            env={"WIKI_EVAL_LOCAL_TOKEN":"fixture","WIKI_EVAL_PROXY_URL":f"http://127.0.0.1:{host.server_port}"}
            with patch.dict(os.environ,env):
                out=adapter.run(packet("solve"),self.root,self.proof)
        finally:
            host.shutdown(); host.server_close(); thread.join()
        self.assertEqual(out["metrics"]["tool_calls"],2)
        self.assertEqual(json.loads((self.work/"answer.json").read_bytes()),{"sample":"cedar"})
        first=json.dumps(provider.seen[0]["input"])
        self.assertIn("A blue gauge matched",first)
        self.assertNotIn("current-sheet.txt",first)
        self.assertNotIn("NEW-SHADE-9412",first)
        self.assertIn("NEW-SHADE-9412",json.dumps(provider.seen[1]["input"]))
        self.assertEqual(self.index.read_text().count("A blue gauge"),0)

    def test_local_stdio_needs_no_credentials(self):
        raw=b"One standalone material."
        (self.root/"session.txt").write_bytes(raw)
        proc=subprocess.run([sys.executable,"-B",str(Path(adapter.__file__).resolve()),
                             "--evidence-dir",str(self.proof)],cwd=self.root,capture_output=True,
                             text=True,check=True,input=json.dumps(packet("ingest")),env={"PATH":os.defpath})
        self.assertEqual(json.loads(proc.stdout)["metrics"],adapter.ZERO)


if __name__=="__main__":
    unittest.main()
