"""Offline evidence, input-boundary and native entry regressions on invented laboratory inventory."""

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
from codex_tools import Stage
from records import digest, display, render

OBS = ('Shelf survey applies to case C only; dates are local.\n'
       '{"asof":"2028-03-08","rows":[{"shelf":"north","net_g":12.00,"currency":"EUR"},'
       '{"shelf":"south","net_g":null,"currency":"USD"},{"shelf":"east","currency":"GBP"}]}\n'
       'The second shelf was inaccessible. Use its value only if a later inspection exists.')
LATER = 'Reinspection of case C.\n{"asof":"2028-03-10","rows":[{"shelf":"south","net_g":9.250}]}'
ATTACHMENT = "line,ink\r\n" + "".join(f"{i},indigo\r\n" for i in range(600))


def packet(phase, arm="wiki"):
    p = dict(protocol="wiki-memory-eval/1",phase=phase,arm=arm,index="memory/INDEX.md",
             memory_dir="memory",work_dir="work",prompt="Reconcile the survey readings.")
    if phase=="ingest":
        p["history_file"]="session.txt"
    return p


def filed(who, value, inputs, reply=None):
    data={"past_task":f"{who} filed the shelf survey.\nPreserve the scope on each original line.",
          "past_inputs":inputs,"own_submission":value}
    if reply is not None:
        data["observed_feedback"]=reply
    return json.dumps(data,ensure_ascii=False)


def prohibited(*args):
    raise AssertionError("unexpected model call")


class RecordTests(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root=Path(td.name)
        self.memory,self.work,self.proofs=(self.root/k for k in ("memory","work","proofs"))
        self.memory.mkdir()
        self.work.mkdir()
        (self.memory/"INDEX.md").write_text("# Project INDEX\n")

    def ingest(self,text):
        (self.root/"session.txt").write_text(text)
        res=adapter.candidate(packet("ingest"),self.root,self.proofs,prohibited)
        self.assertEqual(res["metrics"],adapter.r01.ZERO)

    def view(self):
        return render(self.memory,"Reconcile the survey readings.",self.work)

    def test_full_primary_records_retain_scope_units_orders_precise_numbers_and_missing(self):
        self.ingest(OBS)
        self.ingest(LATER)
        view,pages,anchors,coverage=self.view()
        for material in ("applies to case C only","dates are local","2028-03-08","2028-03-10","The second shelf was inaccessible",
                         '$/rows/0  {"shelf": "north", "net_g": 12.00, "currency": "EUR"}',
                         '$/rows/1  {"shelf": "south", "net_g": null, "currency": "USD"}',
                         '$/rows/2  {"shelf": "east", "currency": "GBP"}',
                         '$/rows/0  {"shelf": "south", "net_g": 9.250}'):
            self.assertIn(material,view)
        self.assertEqual(coverage,{"S1":"complete","S2":"complete"})
        self.assertEqual(len({v["source_path"] for v in anchors}),2)
        for code in ("S1","S2"):
            self.assertIn("Verbatim "+code,pages[f"records/{code}.md"].decode())
        self.assertFalse(any(v.name=="records" for v in self.memory.iterdir()))

    def test_role_binding_keeps_different_result_meanings_and_two_conflicting_filings(self):
        self.ingest(OBS)
        self.ingest(filed("Iris",{"measure":"-","frame":False},{"instrument":'{"port":"red"}'},
                          "Desk acknowledged the form. No measurement was verified."))
        self.ingest(filed("Lin",{"measure":0,"frame":None},{"instrument":'{"port":"green"}'}))
        index,pages,_,_=self.view()
        sec=index.split("## Previously filed actions")[1]
        first,second=sec.split("[[records/S3]]")
        self.assertIn("Iris",first)
        self.assertIn("Earlier input instrument",first)
        self.assertIn("red",first)
        self.assertIn('$/own_submission/measure  "-"',first)
        self.assertIn("No measurement was verified.",first)
        self.assertIn('$/own_submission/measure  0',second)
        self.assertIn('$/own_submission/frame  null',second)
        self.assertIn('No external reply recorded.',second)
        for field in ("Original request","Inputs to this action","Actual submission","External reply","Verbatim S2"):
            self.assertIn(field,pages["records/S2.md"].decode())
        self.assertNotIn("Lin",pages["records/S2.md"].decode())
        self.assertNotIn("No measurement was verified",pages["records/S3.md"].decode())

    def test_long_attachments_single_exact_shared_object_current_body_never_injected(self):
        self.ingest(filed("Iris",{"x":1},{"swatches-last-year":ATTACHMENT}, "Received only."))
        self.ingest(filed("Lin",{"x":2},{"different-prior-name":ATTACHMENT}, "Another observer."))
        (self.work/"new-name-never-published").write_text(ATTACHMENT)
        (self.work/"undisclosed").write_text("UNPUBLISHED-NONCE-658")
        index,pages,anchors,_=self.view()
        target="records/data/"+digest(ATTACHMENT.encode())+".txt"
        self.assertEqual([name for name in pages if name.startswith("records/data/")],[target])
        self.assertEqual(pages[target],ATTACHMENT.encode())
        for n in (1,2):
            self.assertIn(target,pages[f"records/S{n}.md"].decode())
        self.assertNotIn("599,indigo",index)
        self.assertNotIn("UNPUBLISHED-NONCE-658",index)
        self.assertNotIn("new-name-never-published",index)
        self.assertTrue(all((self.memory/v["source_path"]).is_file() for v in anchors))

    def test_large_primary_keeps_complete_source_page_and_labels_excerpt(self):
        doc="\n".join(f"Epoch {i}: a violet instrument on shelf {i} measured {i} grams." for i in range(200))
        self.ingest(doc)
        index,pages,_,coverage=self.view()
        self.assertIn(coverage["S1"],("excerpts","linked"))
        self.assertNotIn("Complete content:",index)
        self.assertIn("Full source in [[records/S1]]",index)
        self.assertIn(doc,pages["records/S1.md"].decode())
        raw=next((self.memory/"source-archive/originals").glob("*.md"))
        self.assertEqual(raw.read_bytes(),doc.encode())

    def test_ambiguous_duplicates_preserve_raw_csv_multiple_blocks_and_escaped_paths(self):
        duplicate='{"x":1,"x":2}'
        self.assertEqual(display(duplicate),duplicate)
        ambiguous='{"past_task":"File board","past_inputs":{},"own_submission":1,"own_submission":2}'
        self.ingest(ambiguous)
        index,pages,_,coverage=self.view()
        self.assertIn("Ambiguous field names",index)
        self.assertIn(ambiguous,pages["records/S1.md"].decode())
        self.assertEqual(coverage,{"S1":"linked"})
        display2=display('Left card.\n{"x/y":1.00}\nMidpoint\n{"a~b":false}\nend')
        self.assertIn('$/',display(OBS))
        self.assertIn('$#block1/x~1y  1.00',display2)
        self.assertIn('$#block2/a~0b  false',display2)
        self.assertIn("Midpoint",display2)
        self.assertIn('$/1  {"bin": "R", "net_kg": "1.20"}',display('bin,net_kg\nL,0.00\nR,1.20'))

    def test_stdio_ingest_zero_and_raw_take_native_route(self):
        (self.root/"session.txt").write_text(OBS)
        outcome=subprocess.run([sys.executable,"-B",adapter.__file__,"--evidence-dir",str(self.proofs)],
                               cwd=self.root,input=json.dumps(packet("ingest")),text=True,capture_output=True,
                               env={"PATH":os.defpath},check=True)
        self.assertEqual(json.loads(outcome.stdout)["metrics"],adapter.r01.ZERO)
        proof=json.loads(next(self.proofs.glob("*.json")).read_bytes())
        self.assertEqual((proof["executor"],proof["receipt_ids"],proof["history_sha256"]),
                         ("source_archive",[],digest(OBS.encode())))
        p=packet("solve","raw")
        self.assertEqual(adapter.candidate(p,self.root,self.proofs,lambda obj,root,s:(p is obj,root,s)),
                         (True,self.root,self.proofs))

    def test_after_submit_failure_preserves_exact_artifact_and_error_receipt(self):
        self.ingest(OBS)
        initial=adapter.shared.inventory(self.memory)
        body=' {"one":null}\n'
        inodes=[]
        def fail(p,shadow,proof):
            Stage(shadow,"solve",shadow/"testlog").call("ANSWER",{"content":body})
            inodes.append((shadow/"work/answer.json").stat().st_ino)
            (proof/"native.json").write_text('{"status":"error","phase":"solve"}')
            raise RuntimeError("offline failure")
        with self.assertRaisesRegex(RuntimeError,"offline failure"):
            adapter.candidate(packet("solve"),self.root,self.proofs,fail)
        self.assertEqual((self.work/"answer.json").read_bytes(),body.encode())
        self.assertEqual((self.work/"answer.json").stat().st_ino,inodes[0])
        self.assertEqual(json.loads((self.proofs/"native.json").read_bytes())["status"],"error")
        self.assertEqual(initial,adapter.shared.inventory(self.memory))
        self.assertFalse(list(self.root.glob(".record-stage-*")))

    def test_offline_real_cli_work_then_record_then_actual_answer(self):
        from governed_proxy import Handler, Relay
        from test_codex_adapter import Budget, OfflineProvider
        self.ingest(OBS)
        self.ingest(filed("Iris",{"n":8},{"reference":"reverse the pin"}, "Scope reader saw only 5 volts."))
        (self.work/"unseen-form").write_text("WORK-CANARY-743")
        choice=' {"new": 3 }\n'
        provider=OfflineProvider([("read_file",{"area":"work","path":"unseen-form"}),
                                  ("read_file",{"area":"memory","path":"[[records/S2]]"}),
                                  ("ANSWER",{"content":choice}),None])
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        server.relay=Relay(self.root/"fake.sqlite",provider,Budget(),ZeroDivisionError)
        server.auth=b"Bearer fixture"
        thread=Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            out=subprocess.run([sys.executable,"-B",adapter.__file__,"--evidence-dir",str(self.proofs)],
                               cwd=self.root,input=json.dumps(packet("solve")),text=True,capture_output=True,check=True,
                               env={"PATH":os.defpath,"WIKI_EVAL_PROXY_URL":f"http://127.0.0.1:{server.server_port}",
                                    "WIKI_EVAL_LOCAL_TOKEN":"fixture"})
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
        self.assertEqual((self.work/"answer.json").read_bytes(),choice.encode())
        self.assertEqual(json.loads(out.stdout)["metrics"]["tool_calls"],3)
        first=json.dumps(provider.seen[0]["input"])
        self.assertIn("Scope reader saw only 5 volts",first)
        self.assertNotIn("WORK-CANARY-743",first)
        self.assertNotIn("unseen-form",first)
        self.assertIn("WORK-CANARY-743",json.dumps(provider.seen[1]["input"]))
        proof=next(p for f in self.proofs.glob("*.json") if (p:=json.loads(f.read_bytes())).get("phase")=="solve")
        self.assertEqual((proof["model"],len(proof["receipt_ids"])),("gpt-6-luna",4))
        self.assertEqual(proof["record_wiki"]["persisted_before_sha256"],proof["record_wiki"]["persisted_after_sha256"])


if __name__=="__main__":
    unittest.main()
