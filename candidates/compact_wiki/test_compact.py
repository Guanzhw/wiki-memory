"""Offline regression for source and delivery paths; fixtures come from invented paper records."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from http.server import ThreadingHTTPServer
from threading import Thread
import unittest
from unittest.mock import patch

import adapter
from compact import Book
from codex_tools import PROJECT_INDEX, Stage


def packet(phase,arm="wiki"):
    p={"protocol":"wiki-memory-eval/1","arm":arm,"phase":phase,"memory_dir":"memory","work_dir":"work",
       "index":"memory/INDEX.md","prompt":"Reconcile the archive for the finch."}
    if phase=="ingest":
        p["history_file"]="session.txt"
    return p


def own(inputs,submitted,reply=None,title="File the paper samples."):
    record={"past_task":title,"past_inputs":inputs,"own_submission":submitted}
    if reply is not None:
        record["observed_feedback"]=reply
    return json.dumps(record,ensure_ascii=False).encode()


class CompactTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.memory,self.work,self.proof=[self.root/d for d in ("memory","work","proof")]
        self.memory.mkdir(); self.work.mkdir()
        self.index=self.memory/"INDEX.md"
        self.index.write_text("# Project INDEX\n")

    def ingest(self,data):
        if isinstance(data,str):
            data=data.encode()
        (self.root/"session.txt").write_bytes(data)
        reply=adapter.candidate(packet("ingest"),self.root,self.proof,lambda *_:self.fail("paid ingest"))
        self.assertEqual(reply["metrics"],adapter.ZERO)

    def test_large_repeated_input_one_addressed_asset_prior_decisions_separate(self):
        source="folio,shade,swatch\r\n"+"".join(f"{i},teal,trial-{i}\r\n" for i in range(800))
        left=own({"cards.csv":source},{"ink":"teal"},"First observer saw 11 GU.")
        right=own({"renamed.csv":source},{"ink":"rose"},"Second observer saw 26 GU.")
        for raw in (left,right,left):
            self.ingest(raw)
        asset=self.memory/"briefs/data"/(hashlib.sha256(source.encode()).hexdigest()+".txt")
        self.assertEqual(asset.read_bytes(),source.encode())
        self.assertEqual(len(list(asset.parent.iterdir())),1)
        for i in (1,2):
            page=(self.memory/f"briefs/S{i}.md").read_text()
            self.assertIn("[[briefs/D1]]",page)
            self.assertNotIn("trial-799",page)
        original_dir=self.memory/"source-archive/originals"
        self.assertEqual({p.read_bytes() for p in original_dir.iterdir()},{left,right})
        doc=(self.memory/"briefs/D1.md").read_text()
        self.assertIn('Columns ["folio","shade","swatch"]',doc)
        self.assertEqual(doc.count("swatch"),1)
        self.assertIn('["799","teal","trial-799"]',doc)
        self.assertIn("cards.csv",doc)
        self.assertIn("renamed.csv",doc)

    def test_visible_compact_actions_feedback_and_truthful_coverage(self):
        self.ingest("One finch record: 6 mm during the first fitting.")
        self.ingest(own({"prior-only":"PAPER-FILE-VALUE"},{"sample":"rose"},"The meter reported 14 mm."))
        self.ingest(own({"prior-only":"PAPER-FILE-VALUE"},{"sample":"rose"},"Later a new meter read 19 mm."))
        self.work.joinpath("undisclosed-current-filename").write_text("PAPER-FILE-VALUE")
        view,anchors,coverage=Book(self.memory).render(self.memory,"Review fitting for finch.",self.work)
        self.assertIn("6 mm",view)
        self.assertIn('{"sample":"rose"}',view)
        self.assertEqual(view.count('{"sample":"rose"}'),1)
        self.assertIn("14 mm",view)
        self.assertIn("19 mm",view)
        self.assertNotIn("PAPER-FILE-VALUE",view)
        self.assertNotIn("undisclosed-current-filename",view)
        self.assertIn("[[briefs/D1]]",view)
        self.assertTrue(all(v=="complete" for v in coverage.values()))
        self.assertTrue(all((self.memory/r["source_path"]).is_file() for r in anchors))
        stage=Stage(self.root,"solve",self.root/"tools")
        for n in ("history","S1","S2","S3","D1"):
            self.assertTrue(stage.call("read_file",{"area":"memory","path":f"[[briefs/{n}]]"}))

    def test_external_large_observation_is_labelled_and_linked_in_full(self):
        text="\n\n".join(f"At observation {i} the finch bit a {i}-mm green ribbon." for i in range(110))
        self.ingest(text)
        view,anchors,coverage=Book(self.memory).render(self.memory,"Which finch bit a green ribbon?",self.work)
        self.assertIn("(linked)",view)
        self.assertIn("excerpts",coverage.values())
        self.assertTrue(anchors)
        self.assertIn(text,(self.memory/"briefs/S1.md").read_text())
        self.assertNotEqual(view.count("green ribbon"),110)

    def test_both_index_paths_equal_during_reader_restored_on_failure(self):
        self.ingest("A finch arrived on Tuesday.")
        mirror=self.memory/PROJECT_INDEX
        old,mirror_old=self.index.read_bytes(),mirror.read_bytes()
        seen=[]
        def reader(p,spool):
            seen.append(p)
            self.assertEqual(self.index.read_bytes(),mirror.read_bytes())
            self.assertIn("Tuesday",mirror.read_text())
            raise RuntimeError("fake provider failure")
        p=packet("solve")
        with self.assertRaises(RuntimeError):
            adapter.candidate(p,self.root,self.proof,reader)
        self.assertIs(seen[0],p)
        self.assertEqual(self.index.read_bytes(),old)
        self.assertEqual(mirror.read_bytes(),mirror_old)

    def test_no_credentials_for_stdio_local_and_unmodified_control_solver(self):
        (self.root/"session.txt").write_text("A small independent note.")
        r=subprocess.run([sys.executable,"-B",str(Path(adapter.__file__).resolve()),"--evidence-dir",str(self.proof)],
                         cwd=self.root,input=json.dumps(packet("ingest")),text=True,capture_output=True,
                         env={"PATH":os.defpath},check=True)
        self.assertEqual(json.loads(r.stdout)["metrics"],adapter.ZERO)
        proof=json.loads(next(self.proof.glob("*.json")).read_bytes())
        self.assertEqual((proof["executor"],proof["model"],proof["receipt_ids"]),("source_archive",None,[]))
        p=packet("solve","raw")
        def passthrough(obj,evidence):
            self.assertIs(obj,p); self.assertEqual(evidence,self.proof)
            return "baseline"
        self.assertEqual(adapter.candidate(p,self.root,self.proof,passthrough),"baseline")

    def test_real_cli_with_fake_upstream_sees_only_history_then_reads_and_submits(self):
        from governed_proxy import Handler, Relay
        from test_codex_adapter import OfflineProvider, Budget
        self.ingest("The finch on the earlier docket was blue.")
        self.ingest(own({"old-file":"Past tab."},{"parcel":"Maple"},"A copper strap was used."))
        (self.work/"fixture-case-nonce").write_text("CURRENT-NONCE-7219")
        provider=OfflineProvider([("read_file",{"area":"work","path":"fixture-case-nonce"}),
                                  ("read_file",{"area":"memory","path":"[[briefs/S2]]"}),
                                  ("ANSWER",{"content":'{"paper":"mint"}'}),None])
        host=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        host.relay=Relay(self.root/"fixture.sqlite",provider,Budget(),ZeroDivisionError)
        host.auth=b"Bearer fixture"
        thread=Thread(target=host.serve_forever,daemon=True);thread.start()
        try:
            with patch.dict(os.environ,{"WIKI_EVAL_PROXY_URL":f"http://127.0.0.1:{host.server_port}",
                                        "WIKI_EVAL_LOCAL_TOKEN":"fixture"}):
                reply=adapter.run(packet("solve"),self.root,self.proof)
        finally:
            host.shutdown();host.server_close();thread.join()
        self.assertEqual(reply["metrics"]["tool_calls"],3)
        first=json.dumps(provider.seen[0]["input"])
        self.assertIn("A copper strap was used",first)
        self.assertNotIn("CURRENT-NONCE-7219",first)
        self.assertNotIn("fixture-case-nonce",first)
        self.assertIn("CURRENT-NONCE-7219",json.dumps(provider.seen[1]["input"]))
        self.assertEqual(json.loads((self.work/"answer.json").read_bytes()),{"paper":"mint"})
        paid=[json.loads(p.read_bytes()) for p in self.proof.glob("*.json")
              if json.loads(p.read_bytes()).get("phase")=="solve"]
        self.assertEqual((len(paid),len(paid[0]["receipt_ids"])),(1,4))
        self.assertIn("coverage",paid[0]["compact_wiki"])


if __name__=="__main__":
    unittest.main()
