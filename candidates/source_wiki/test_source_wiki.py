"""Public, synthetic postcards only; never imports an evaluation case or a grader."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import adapter
from codex_tools import Stage
from source_wiki import Archive, CATALOG, CATALOG_LINK, digest, source_info


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True).encode()


def submission(text="My postcard", answer=None, feedback=None):
    payload={"past_task":text, "past_inputs":{"card":"Blank cream paper."}, "own_submission":answer}
    if feedback is not None:
        payload["observed_feedback"]=feedback
    return encode(payload)


def packet(phase="ingest", arm="wiki"):
    obj={"protocol":"wiki-memory-eval/1", "phase":phase, "arm":arm, "memory_dir":"memory",
         "work_dir":"work", "index":"memory/INDEX.md", "prompt":"Maintain our field notes."}
    if phase=="ingest":
        obj["history_file"]="session.txt"
    return obj


class SourceWikiTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.memory=self.root / "memory"
        self.work=self.root / "work"
        self.memory.mkdir()
        self.work.mkdir()
        self.idx=self.memory/"INDEX.md"
        self.idx.write_text("# Postcards\n")
        self.evidence=self.root/"proof"
        self.seen=[]

    def natural(self,body):
        (self.root/"session.txt").write_bytes(body)

    def must_not_run(self,*args):
        self.fail("archive-only path invoked a model")

    def test_source_bytes_dedup_navigation_and_literal_search(self):
        text="# 岛屿\r\nAmber ribbon, three shells.  \r\n".encode()
        archive=Archive(self.memory,text)
        self.assertEqual(archive.source.read_bytes(),text)
        self.assertEqual(digest(text),archive.receipt()["source_sha256"])
        same=Archive(self.memory,text)
        self.assertFalse(same.created)
        self.assertEqual(same.source,archive.source)
        self.assertEqual(same.receipt()["source_count"],1)
        self.assertEqual(self.idx.read_text().count(CATALOG_LINK),1)
        self.assertNotIn("shells",self.idx.read_text())
        stage=Stage(self.root,"solve",self.root/"audit")
        catalog=stage.call("read_file",{"area":"memory","path":CATALOG_LINK})
        link=next(line[2:] for line in catalog.splitlines() if line.startswith("- "))
        self.assertIn("|岛屿]]",link)
        read=stage.call("read_file",{"area":"memory","path":link})
        self.assertEqual(read.splitlines(),text.decode().splitlines())
        hits=json.loads(stage.call("search_memory",{"query":"three shells"}))
        self.assertIn(archive.receipt()["source_path"],{hit[0] for hit in hits})

    def test_navigation_uses_public_titles_or_source_number_for_untitled_json(self):
        title="Ceramics " * 24 + "list"
        material=encode({"title":title, "body":"original clay note never belongs in navigation"})
        archive=Archive(self.memory,material)
        self.assertEqual(archive.source.read_bytes(),material)
        Archive(self.memory,b'{"ledger":{"long_field":"private dye shade"}}')
        Archive(self.memory,b"One unheaded observation without any title")
        catalog=(self.memory/CATALOG).read_text()
        self.assertIn(title,catalog)
        self.assertIn("|Source material 2]]",catalog)
        self.assertIn("|Source material 3]]",catalog)
        self.assertNotIn("private dye",catalog)
        self.assertNotIn("original clay",catalog)
        self.assertNotIn("One unheaded",catalog)
        for page in (self.idx,):
            self.assertNotIn(title,page.read_text())

    def test_conflicts_remain_independently_linked_and_unique(self):
        one=Archive(self.memory,b"Card rack\nUse the west shelf.")
        two=Archive(self.memory,b"Card rack\nMove to the east shelf.")
        source_index=(self.memory/CATALOG).read_text()
        self.assertNotEqual(one.source,two.source)
        self.assertEqual(two.receipt()["source_count"],2)
        self.assertEqual(source_index.count("|Card rack]]"),2)
        self.assertIn("west",one.source.read_text())
        self.assertIn("east",two.source.read_text())

    def test_writers_can_replace_index_without_orphaning_previous_topics_or_sources(self):
        self.idx.write_text("# Decisions\n- [[topics/old|Old notebook]]\n- [Hats](hats.md)\n")
        self.natural(b"Card stock\nIvory from the west supplier.")
        def writer(body,spool):
            self.seen.append(body)
            self.assertIn(CATALOG_LINK,self.idx.read_text())
            stage=Stage(self.root,"ingest",self.root/"audit")
            stage.call("write_page",{"path":"INDEX.md","content":"# New desk\n* [[topics/current]]"})
            stage.call("write_page",{"path":CATALOG,"content":"# Stock"})
            source=next((self.memory/"source-archive/originals").glob("*.md"))
            stage.call("write_page",{"path":source.relative_to(self.memory).as_posix(),"content":"overwritten"})
            (spool/"provider-stage.json").write_text(json.dumps({"stage":"provider-stage","status":"ok",
                                    "receipt_ids":["actual-call"],"model":adapter.baseline.MODEL}))
            return {"status":"ok","metrics":{"input_tokens":13}}
        result=adapter.candidate(packet(),self.root,self.evidence,writer)
        self.assertEqual(result["metrics"]["input_tokens"],13)
        self.assertEqual(len(self.seen),1)
        self.assertIn("already archived",self.seen[0]["prompt"])
        index=self.idx.read_text()
        for entry in ("[[topics/old|Old notebook]]","[Hats](hats.md)","[[topics/current]]",CATALOG_LINK):
            self.assertEqual(index.count(entry),1)
        self.assertEqual((self.memory/adapter.PROJECT_INDEX).read_text(),index)
        proof=json.loads((self.evidence/"provider-stage.json").read_text())
        self.assertEqual(proof["receipt_ids"],["actual-call"])
        self.assertEqual(proof["executor"],"codex_cli")
        info=proof["source_wiki"]
        self.assertEqual((self.memory/info["source_path"]).read_bytes(),(self.root/"session.txt").read_bytes())
        self.assertEqual(info["index_sha256"],digest(self.idx.read_bytes()))
        self.assertEqual(info["catalog_sha256"],digest((self.memory/CATALOG).read_bytes()))
        self.assertEqual(info["original_packet_sha256"],adapter.packet_digest(packet()))

    def test_only_committed_envelopes_take_the_zero_request_path(self):
        near=[b'{"own_submission":{}}',b'{"past_task":"public riddle","past_inputs":{}}',
              b'{"title":"own_submission","body":"A quotation, not a completed delivery."}']
        for raw in near:
            self.assertEqual(source_info(raw)[0],"external_material")
        raw=submission("Prepare a small postcard.",{"paper":"ivory"},"The ink was still damp.")
        self.natural(raw)
        result=adapter.candidate(packet(),self.root,self.evidence,self.must_not_run)
        self.assertEqual(result["metrics"],adapter.ZERO)
        [f]=self.evidence.glob("*.json")
        receipt=json.loads(f.read_text())
        self.assertEqual(receipt["source_wiki"]["kind"],"own_submission")
        self.assertEqual(receipt["model"],None)
        self.assertEqual(receipt["receipt_ids"],[])
        self.assertEqual(receipt["metrics"],adapter.ZERO)
        self.assertEqual((self.memory/receipt["source_wiki"]["source_path"]).read_bytes(),raw)
        self.assertNotIn("still damp",self.idx.read_text())

    def test_solve_and_control_arms_are_unmodified(self):
        for phase,arm in (("solve","wiki"),("solve","none"),("solve","raw"),("ingest","raw")):
            obj=packet(phase,arm)
            def unchanged(body,evidence):
                self.assertIs(body,obj)
                self.assertEqual(evidence,self.evidence)
                self.assertFalse((self.memory/CATALOG).exists())
                return "baseline"
            self.assertEqual(adapter.candidate(obj,self.root,self.evidence,unchanged),"baseline")
        # Actual run entry dispatches the original packet, root, evidence, URL and token.
        obj=packet("solve")
        with patch.object(adapter.baseline,"run",return_value="existing CLI") as call:
            with patch.dict(os.environ,{"WIKI_EVAL_PROXY_URL":"fixture-only","WIKI_EVAL_LOCAL_TOKEN":"fake"}):
                self.assertEqual(adapter.run(obj,self.root,self.evidence),"existing CLI")
            call.assert_called_once_with(obj,self.root,"fixture-only","fake",evidence=self.evidence)

    def test_stdio_archives_without_credentials_or_request_configuration(self):
        self.natural(submission(answer=None))
        prog=Path(adapter.__file__).resolve()
        process=subprocess.run([sys.executable,"-B",str(prog),"--evidence-dir",str(self.evidence)],
                 input=json.dumps(packet()),text=True,cwd=self.root,capture_output=True,
                 env={"PATH":os.defpath,"LANG":"C.UTF-8"},check=True)
        self.assertEqual(json.loads(process.stdout),{"status":"ok","metrics":adapter.ZERO})
        self.assertEqual(len(list(self.evidence.glob("*.json"))),1)
        self.assertEqual(len(list((self.memory/"source-archive/originals").glob("*.md"))),1)

    def test_no_future_submission_appears_in_independent_observation(self):
        self.natural(b"Independent tray inventory\nPurple string is available.")
        (self.work/"answer.json").write_text('{"uncommitted":"a private draft"}')
        inspected=[]
        def model(body,spool):
            inspected.append(body)
            source=next((self.memory/"source-archive/originals").glob("*.md"))
            self.assertNotIn(b"a private draft",source.read_bytes())
            self.assertEqual(source.read_bytes(),(self.root/"session.txt").read_bytes())
            (spool/"stage.json").write_text('{"stage":"stage","status":"ok","receipt_ids":["one"]}')
            return {"status":"ok","metrics":{}}
        adapter.candidate(packet(),self.root,self.evidence,model)
        self.assertEqual(len(inspected),1)
        self.assertEqual(len(list((self.memory/"source-archive/originals").glob("*.md"))),1)
        self.natural(submission(answer={"now_committed":"gold twine"}))
        adapter.candidate(packet(),self.root,self.evidence,self.must_not_run)
        sources=[p.read_bytes() for p in (self.memory/"source-archive/originals").glob("*.md")]
        self.assertTrue(any(b"gold twine" in text for text in sources))
        self.assertFalse(any(b"a private draft" in text for text in sources))


if __name__ == "__main__":
    unittest.main()
