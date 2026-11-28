"""Compare both frozen policies on the same invented paper order, with no provider access."""

from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


HERE = Path(__file__).resolve().parent


def load(name, path):
    spec = spec_from_file_location(name, path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


v2 = load("candidate_for_test", HERE / "adapter.py")
v1 = load("original_for_test", v2.V1 / "adapter.py")
MISSING = object()
PACKET = {"protocol":"wiki-memory-eval/1", "phase":"ingest", "arm":"wiki", "history_file":"session.txt",
          "memory_dir":"memory", "work_dir":"work", "index":"memory/INDEX.md", "prompt":"Maintain notes."}


def finished(feedback=MISSING):
    obj={"past_task":"Choose a paper stock.", "past_inputs":{"order":"Two cards."},
         "own_submission":{"stock":"linen"}}
    if feedback is not MISSING:
        obj["observed_feedback"]=feedback
    return json.dumps(obj, ensure_ascii=False).encode()


def replay(entry, body, packet=PACKET):
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        (root/"memory").mkdir()
        (root/"work").mkdir()
        (root/"memory/INDEX.md").write_text("# Project INDEX\n")
        (root/"session.txt").write_bytes(body)
        evidence=root/"evidence"
        calls=[]
        def writer(effective, spool):
            calls.append(effective)
            (spool/"mock-stage.json").write_text(json.dumps({
                "stage":"mock-stage","receipt_ids":["mock-receipt"],"status":"ok","model":"fixture"}))
            return {"status":"ok","metrics":{"input_tokens":19,"output_tokens":7}}
        result=entry.candidate(packet,root,evidence,writer)
        [proof]=[json.loads(f.read_bytes()) for f in evidence.glob("*.json")]
        memory={p.relative_to(root/"memory").as_posix():p.read_bytes() for p in (root/"memory").rglob("*")
                if p.is_file()}
        return calls,result,proof,memory


class FeedbackWikiTests(unittest.TestCase):
    def test_same_submitted_work_and_feedback_changes_only_maintenance_decision(self):
        data=finished("At the window the linen showed a blue cast.")
        old,new=replay(v1,data),replay(v2,data)
        self.assertEqual(len(old[0]),0)
        self.assertEqual(len(new[0]),1)
        self.assertEqual(new[0][0]["prompt"],PACKET["prompt"]+" "+v1.MAINTENANCE_NOTE)
        self.assertEqual(old[1]["metrics"]["input_tokens"],0)
        self.assertEqual(new[1]["metrics"],{"input_tokens":19,"output_tokens":7})
        self.assertEqual(old[3],new[3])
        self.assertEqual(new[3][new[2]["source_wiki"]["source_path"]],data)
        self.assertEqual(new[2]["history_sha256"] if "history_sha256" in new[2] else
                         new[2]["source_wiki"]["source_sha256"],old[2]["history_sha256"])
        self.assertEqual(new[2]["source_wiki"]["maintenance_trigger"],"observed_feedback")
        self.assertEqual(new[2]["source_wiki"]["kind"],"own_submission")
        self.assertEqual(new[2]["receipt_ids"],["mock-receipt"])
        self.assertEqual(old[2]["receipt_ids"],[])

    def test_absent_blank_or_nonstring_feedback_does_not_start_writer(self):
        for feedback in (MISSING,None,"","   \t\n","\u3000",False,0,{},["text"]):
            with self.subTest(feedback=repr(feedback)):
                data=finished(feedback)
                old,new=replay(v1,data),replay(v2,data)
                self.assertEqual(new[0],[])
                self.assertEqual(new[1],old[1])
                self.assertEqual(new[2]["executor"],"source_archive")
                self.assertEqual(new[2]["source_wiki"],old[2]["source_wiki"])
                self.assertEqual(new[3],old[3])

    def test_any_nonempty_string_triggers_without_semantic_or_format_test(self):
        for feedback in ("0","{}","  👋  ","y","\nNo change.", '{"future":null}'):
            with self.subTest(feedback=feedback):
                calls,_,proof,_=replay(v2,finished(feedback))
                self.assertEqual(len(calls),1)
                self.assertEqual(proof["executor"],"codex_cli")

    def test_independent_materials_preserve_v1_maintenance_and_frozen_v1_is_independent(self):
        self.assertIsNot(v1.Archive,v2.entry.Archive)
        for data in (b"# Invoices\nPaper bought Friday.",b'{"observed_feedback":"yes","source":"desk"}'):
            old,new=replay(v1,data),replay(v2,data)
            self.assertEqual(old[0],new[0])
            self.assertEqual(len(new[0]),1)
            self.assertEqual(old[2]["source_wiki"],new[2]["source_wiki"])
            self.assertEqual(old[3],new[3])

    def test_solve_and_other_arms_pass_through_without_opening_materials(self):
        for phase,arm in (("solve","wiki"),("solve","none"),("solve","raw"),("ingest","raw")):
            p=dict(PACKET,phase=phase,arm=arm)
            calls=[]
            def driver(body,dest):
                calls.append((body,dest))
                return "baseline"
            self.assertEqual(v2.candidate(p,None,"evidence",driver),"baseline")
            self.assertIs(calls[0][0],p)
            self.assertEqual(len(calls),1)

    def test_stdio_local_path_needs_no_provider_credentials(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/"memory").mkdir()
            (root/"work").mkdir()
            (root/"session.txt").write_bytes(finished(" \n "))
            proc=subprocess.run([sys.executable,"-B",str(HERE/"adapter.py"),"--evidence-dir",str(root/"proof")],
                                input=json.dumps(PACKET),text=True,capture_output=True,check=True,
                                cwd=root,env={"PATH":os.defpath,"LANG":"C.UTF-8"})
            self.assertEqual(json.loads(proc.stdout)["metrics"],v1.ZERO)


if __name__ == "__main__":
    unittest.main()
