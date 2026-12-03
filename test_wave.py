"""Offline tests use only v2.1 dev fixtures and scripted upstream responses."""
from pathlib import Path
import hashlib
import json
import shutil
import tempfile
import unittest
import run_wave as w
import subprocess
import sys


def fixture(where):
    root=where/"eval";root.mkdir()
    filelist=[*w.FROZEN_RUNNER.values(),"episodes/readback.py","replay.py","episodes/__init__.py","episodes/feedback.py"]
    for n in filelist:
        p=root/n;p.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(w.OLD_EVAL/n,p)
    if w.RUNTIME:
        old=w.study.read(w.study.OLD/"dev/parallel-config.json")["canonical_config"]
    else:
        old={"scenarios":{"feedback":{"module":w.study.digest(root/"episodes/feedback.py")}}}
    files={n:w.study.digest(root/n) for n in filelist}
    m={"version":"dev-integration-fixture","split":"dev","scenarios":{"feedback":old["scenarios"]["feedback"]},
       "files":files,**{k:files[n] for k,n in w.FROZEN_RUNNER.items()}}
    extra=where/"extra.txt"
    extra.write_text("fixture sidecar")
    m["extra_files"]={extra.name:w.study.digest(extra)}
    w.study.save(where/"freeze.json",m)
    return root


class Tests(unittest.TestCase):
    def test_public_entrypoint_and_frozen_form(self):
        cli=[sys.executable,"-B",str(w.HERE/"run_wave.py")]
        subprocess.run(cli+["--help"],capture_output=True,check=True)
        with tempfile.TemporaryDirectory() as t:
            root=fixture(Path(t))
            cmd=cli+["verify","--eval-root",str(root),"--split","dev"]
            verified=json.loads(subprocess.check_output(cmd))
            self.assertTrue(verified["files"])
            self.assertEqual(verified["extra_files"],1)
            for target in (root/"episodes/feedback.py",root.parent/"extra.txt"):
                with self.subTest(target=target.name):
                    original=target.read_bytes()
                    target.write_bytes(original+b"# changed")
                    invalid=subprocess.run(cmd,capture_output=True,text=True)
                    self.assertNotEqual(invalid.returncode,0)
                    self.assertIn("checksum mismatch",invalid.stderr)
                    target.write_bytes(original)

    @unittest.skipUnless(w.RUNTIME, "historical Codex integration requires the original runtime bundle")
    def test_new_root_offline_raw_archival_and_no_double_billing(self):
        from test_study import Provider,Budget
        with tempfile.TemporaryDirectory() as t:
            base=Path(t);root=fixture(base);out=base/"wave"
            c=w.STUDY_DIR/"candidates/source_wiki/adapter.py"
            args=w.parse(["run","--eval-root",str(root),"--scenario","feedback","--split","dev",
                          "--out",str(out),"--adapter",str(c)])
            server=Provider();ctx=(server,Budget());original=w.publish_run(args,ctx)
            self.assertEqual(original["all"]["assigned"],4)
            self.assertEqual(original["primary"]["assigned"],3)
            self.assertEqual(original["cost"]["local_archives"],3)
            self.assertEqual(original["cost"]["requests"],len(server.seen))
            self.assertEqual(w.study.read(out/"freeze.json")["eval_root"],str(root))
            ids=[r["response_id"] for a in original["projects"]["feedback"]["actions"] for s in a["stages"] for r in s["receipts"]]
            self.assertEqual(len(ids),len(set(ids)))
            args.resume=True
            self.assertEqual(w.publish_run(args,ctx),original)
            self.assertEqual(len(server.seen),len(ids))
            # Byte changes to even an unselected input listed in the freeze are rejected.
            with (root/"episodes/feedback.py").open("a") as f:f.write("\n# changed\n")
            with self.assertRaisesRegex(ValueError,"checksum mismatch"):w.publish_run(args,ctx)
            self.assertEqual(len(server.seen),len(ids))

    def test_post_seal_grade_comes_from_own_public_post(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as t:
            base=Path(t);root=fixture(base);wave=base/"synthetic-wave";split=wave/"confirmation";split.mkdir(parents=True)
            (root/"episodes/feedback.py").write_text("def feedback(event,answer,split): return 'synthetic receipt'\n"
                "def grade_with_history(event,answer,split,submitted): return (answer['ok'] and submitted['before']['ok'], 'fixture')\n")
            from contextlib import closing
            with closing(sqlite3.connect(split/"ledger.sqlite3")) as db:
                db.execute("CREATE TABLE outcomes(project,arm,pos,event_id,status,answer)")
                db.execute("CREATE TABLE public_posts(project,arm,pos,body)")
                with db:
                    for i,name in enumerate(("before","transfer","exception","diagnose"),2):
                        db.execute("INSERT INTO outcomes VALUES('feedback','wiki',?,?,?,?)",
                                   (i,name,"pass",json.dumps({"ok":name!="before"})))
                    db.execute("INSERT INTO public_posts VALUES('feedback','wiki',2,?)",
                               (json.dumps({"own_submission":{"ok":False},"observed_feedback":"synthetic receipt"}),))
                acts=[{"event":n,"position":i,"grade":"pass","stages":[],"cost":w.sum_cost([])}
                      for i,n in enumerate(("before","transfer","exception","diagnose"),2)]
                projects={"feedback":{"origin":str(wave),"origin_kind":"fresh","actions":acts,"cost":w.sum_cost([])}}
                doc=w.effective(projects,root,{},"pin","fresh-wave","confirmation")
                self.assertEqual(doc["primary"],{"assigned":3,"pass":2,"wrong":1})
                self.assertEqual(doc["projects"]["feedback"]["actions"][-1]["provisional_grade"],"pass")
                with db:db.execute("UPDATE public_posts SET body='{}'")
                with self.assertRaisesRegex(ValueError,"receipt differs"):w.effective(projects,root,{},"pin","fresh-wave","confirmation")
    
    def test_changed_task_cannot_reuse_results(self):
        a={"module":"m","events":"a","extra_sha256":["x"]}
        for altered in (dict(a,module="X"),dict(a,events="X"),dict(a,extra_sha256=["Y"])):
            with self.assertRaisesRegex(ValueError,"dependency differs"):w.borrowed_inputs(a,altered,{},"continuous")
        with self.assertRaisesRegex(ValueError,"only the two unchanged"):w.borrowed_inputs(a,a,{},"feedback")


if __name__=="__main__":
    unittest.main()
