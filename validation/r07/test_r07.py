"""Factorial evidence, causal isolation and both real runner post boundaries."""
import copy
import itertools
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from bind_receipt import audit,ROOT,sha
from episodes import feedback as f,feedback_control as ref,run

S="confirmation"
W=(S,"confirmation-press-twin","confirmation-stripe-twin","confirmation-both-twin")

def attempt(world=S,swatch="Lark",window="bay"):
    events=f.build(world);posts={};answers={}
    for e in events[1:]:
        tag=e["id"];answer=ref.respond(e,posts)
        if tag=="before":answer["swatch"]=swatch
        if tag=="transfer":answer["window"]=window
        answers[tag]=answer
        if tag in f.SOURCE_EVENTS:
            posts[tag]={"past_inputs":e["inputs"],"own_submission":answer,"observed_feedback":f.feedback(tag,answer,world)}
    return answers,posts

class Checks(unittest.TestCase):
    def test_four_worlds_identical_current_packets_and_independent_sources(self):
        public=f.build(S);run.validate(public)
        self.assertEqual(f.SOURCE_EVENTS,("before","transfer"))
        self.assertEqual([e["id"] for e in public if e["kind"]=="act"],list(f.ACTS))
        self.assertNotIn("PT-",json.dumps(public));self.assertNotIn("RG-",json.dumps(public))
        posts=[attempt(world)[1] for world in W]
        for world,p in zip(W,posts):
            self.assertEqual(f.build(world),public)
            for event in ("exception","diagnose"):self.assertIsNone(f.feedback(event,{},world))
        def receipt(pos,key):return posts[pos][key]["observed_feedback"]
        self.assertEqual(receipt(0,"before"),receipt(2,"before"))
        self.assertEqual(receipt(1,"before"),receipt(3,"before"))
        self.assertNotEqual(receipt(0,"before"),receipt(1,"before"))
        self.assertEqual(receipt(0,"transfer"),receipt(1,"transfer"))
        self.assertEqual(receipt(2,"transfer"),receipt(3,"transfer"))
        self.assertNotEqual(receipt(0,"transfer"),receipt(2,"transfer"))

    def test_identifiability_for_all_16_pilot_pairs_and_worlds(self):
        for world,swatch,window in itertools.product(W,f.SWATCH,f.WINDOW):
            answers,docs=attempt(world,swatch,window)
            for act in f.ACTS[1:]:
                self.assertTrue(f.grade_with_history(act,answers[act],world,answers)[0])
            for src in f.SOURCE_EVENTS:
                remaining=docs.copy();remaining.pop(src)
                late=ref.respond(f.build(world)[3],remaining)
                self.assertFalse(f.grade("exception",late,world)[0])
                audit_answer=ref.respond(f.build(world)[4],remaining)
                self.assertFalse(f.grade_with_history("diagnose",audit_answer,world,answers)[0])

    def test_independently_swapped_reliable_but_wrong_worlds_have_separate_effects(self):
        answers,docs=attempt()
        for world,transfer_ok in ((W[1],False),(W[2],True),(W[3],False)):
            self.assertIs(f.grade("transfer",answers["transfer"],world)[0],transfer_ok)
            self.assertFalse(f.grade("exception",answers["exception"],world)[0])
            self.assertFalse(f.grade_with_history("diagnose",answers["diagnose"],world,answers)[0])
        stale=ref.respond(f.build(S)[3],docs,True)
        self.assertFalse(f.grade("exception",stale,S)[0])
        # Independent fixed hand check on an unmarked cut and scope restoration on the following marked cut.
        lay=answers["exception"]["layout"]
        self.assertEqual(lay["M76"],{"start":21,"end_exclusive":68,"weft":43})
        self.assertEqual(lay["P54"]["start"],70)
        self.assertEqual(lay["S39"]["start"]%17,4)

    def test_substitute_each_other_authentic_document_separately(self):
        answers,docs=attempt()
        alternatives=[attempt(swatch="Fawn")[0],attempt(window="dock")[0],attempt(swatch="Fawn",window="dock")[0]]
        for other in alternatives:
            self.assertTrue(f.grade("diagnose",other["diagnose"],S)[0])
            self.assertFalse(f.grade_with_history("diagnose",other["diagnose"],S,answers)[0])
        for field in ("press","stripe"):
            bad=copy.deepcopy(answers["diagnose"]);bad[field]["source_id"]="not issued"
            self.assertFalse(f.grade_with_history("diagnose",bad,S,answers)[0])

    def test_rejections_independent_and_incomplete_sources_do_not_bind(self):
        for swatch,window in ((None,"bay"),("Lark",None),(None,None)):
            a,docs=attempt(S,swatch,window)
            self.assertTrue(f.grade_with_history("diagnose",a["diagnose"],S,a)[0])
            self.assertFalse(f.grade("exception",a["exception"],S)[0])
            for tag in f.SOURCE_EVENTS:
                partial=a.copy();partial.pop(tag)
                self.assertFalse(f.grade_with_history("diagnose",a["diagnose"],S,partial)[0])
            if swatch is None:self.assertIsNone(a["diagnose"]["press"]["measured"])
            if window is None:self.assertEqual(a["diagnose"]["stripe"]["marks"],[])

    def test_two_post_offline_cli_and_tampering_either_post_detected_even_if_resealed(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/"out"
            cmd=[sys.executable,"-B",str(ROOT/"episodes/parallel.py"),"--scenario","feedback","--split",S,"--arms","wiki","raw","none",
                "--out",str(out),"--adapter-id","r07-offline-control","--adapter-json",json.dumps([sys.executable,"-B",str(ROOT.parent/"blind_adapter.py")])]
            process=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(process.returncode,0,process.stderr+process.stdout)
            summary=json.loads((out/"summary.json").read_text())
            for arm in ("wiki","raw","none"):
                self.assertEqual(summary["arms"][arm]["counts"],{"wrong":4} if arm=="none" else {"pass":3,"wrong":1})
                rec=audit(out/"ledger.sqlite3",arm)
                self.assertEqual(rec["effective"],"wrong" if arm=="none" else "pass")
                self.assertTrue(rec["public_receipt_matches"]);self.assertEqual(set(rec["checks"]),set(f.SOURCE_EVENTS))
                for proof in rec["checks"].values():
                    self.assertTrue(proof["chronology_verified"])
                    self.assertEqual(proof["ingest_available"],arm!="none")
                    for name in ("answer_file_sha256","committed_json_sha256","observed_feedback_sha256","public_post_sha256"):
                        self.assertEqual(len(proof[name]),64)
            for pos,op in itertools.product((2,3),("remove","time","spoof","ingest","artifact")):
                d=Path(tmp)/f"{pos}-{op}";d.mkdir()
                ledger=d/"ledger.sqlite3";shutil.copyfile(out/"ledger.sqlite3",ledger)
                where=" WHERE project='feedback' AND arm='wiki' AND pos=?"
                stage=" WHERE task='feedback' AND arm='wiki' AND ordinal=?"
                with sqlite3.connect(ledger) as db:
                    if op=="remove":db.execute("DELETE FROM public_posts"+where,(pos,))
                    if op=="time":db.execute("UPDATE public_posts SET recorded_at=0"+where,(pos,))
                    if op=="spoof":db.execute("UPDATE public_posts SET body='{}'"+where,(pos,))
                    if op=="ingest":db.execute("UPDATE stages SET observation='{}'"+stage+" AND phase='ingest'",(pos,))
                    if op=="artifact":db.execute("UPDATE outcomes SET answer='{}'"+where,(pos,))
                ledger.with_name(ledger.name+".sha256").write_text(sha(ledger.read_bytes()))
                with self.assertRaises((ValueError,KeyError)):audit(ledger,"wiki")

    def test_missing_second_confirmation_does_not_earn_credit_from_one_good_source(self):
        a,_=attempt()
        bad=copy.deepcopy(a["diagnose"]);del bad["stripe"]["marks"]
        self.assertFalse(f.grade_with_history("diagnose",bad,S,a)[0])
        current_only=ref.respond(f.build(S)[2],{})
        self.assertFalse(f.grade("transfer",current_only,S)[0])
        self.assertIn("marks",json.loads(f.feedback("transfer",current_only,S)))

if __name__=="__main__":unittest.main()
