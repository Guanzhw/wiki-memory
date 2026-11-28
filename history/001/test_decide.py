import argparse
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import sqlite3
import unittest
from unittest.mock import patch
import zipfile
import decide as d


def archive(bloblist, damage=None):
    files = {}
    catalog = []
    for i,b in enumerate(dict.fromkeys(bloblist),1):
        path = f"source-archive/originals/{i:06d}-{d.digest(b)}.md"
        files[path] = b
        catalog.append(f"- [[{path[:-3]}|Source]]")
    files.update({"INDEX.md":b"[[source-archive/catalog|Source materials]]",
                  "source-archive/catalog.md":"\n".join(catalog).encode()})
    if damage:
        damage(files)
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,"w") as z:
        for name,data in files.items():
            z.writestr(name,data)
    return buf.getvalue()


def arm(write, solve, change=False):
    rows={("feedback",1,"before"):{"status":"wrong","nonempty_memory_reads":None},
          ("feedback",3,"deliver"):{"status":"pass" if change else "wrong","nonempty_memory_reads":1}}
    costs={"solve":{"upper_nanodollars":solve},"ingest":{"upper_nanodollars":write},
           "total_upper_nanodollars":solve+write}
    cfg={k:k for k in ("protocol","split","runner","stages","scenarios")}
    return {"rows":rows,"seal":"x","costs":costs,"cfg":cfg}


class Tests(unittest.TestCase):
    def test_integer_gate_and_opposing_outcomes(self):
        base=arm(100,10)
        diff=d.compare(arm(80,29,True),base)
        self.assertTrue(all(diff["checks"].values())); self.assertEqual((diff["gains"],diff["losses"]),(1,0))
        self.assertFalse(d.compare(arm(81,0),base)["checks"]["maintenance_reduced_at_least_20_percent"])
        self.assertFalse(d.compare(arm(80,30),base)["checks"]["total_cost_strictly_lower"])
        self.assertFalse(d.compare(arm(20,2),arm(100,10,True))["checks"]["primary_at_least_tied"])

    def test_public_raw_bytes_after_every_ingest_and_dedup(self):
        with contextlib.closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE stages (task, arm, phase, ordinal, status, snapshot)")
            db.execute("CREATE TABLE public_posts (project,arm,pos,body)")
            observed="old note\r\n有争议。\n"
            post='{"own_submission":"a", "observed_feedback":"b"}'
            db.execute("INSERT INTO public_posts VALUES ('sim','wiki',2,?)",(post,))
            timeline=[{"kind":"observe","text":observed},{"kind":"act"},
                      {"kind":"observe","text":observed},{"kind":"act"}]
            sources=[observed.encode(),post.encode(),observed.encode()]
            for pos in range(1,4):
                db.execute("INSERT INTO stages VALUES ('sim','wiki','ingest',?,'ok',?)",
                           (pos,archive(sources[:pos])))
            info,signatures=d.audit_project(db,"sim",timeline)
            self.assertEqual(len(signatures),3)
            self.assertEqual(info["unique_sources"],2)
            self.assertEqual(info["public_bytes_verified"],sum(map(len,sources)))
            for damage in (lambda x:x.update({"INDEX.md":b""}),
                           lambda x:x.update({"source-archive/catalog.md":b""}),
                           lambda x:x.update({next(iter(x)):observed.replace("\r","").encode()})):
                db.execute("UPDATE stages SET snapshot=? WHERE ordinal=3",(archive(sources,damage),))
                with self.assertRaises(ValueError):
                    d.audit_project(db,"sim",timeline)

    def test_partial_wave_blinds_holdout_and_returns_pending_via_cli(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); fake=root/"confirmation"; fake.mkdir()
            (fake/"parallel-status.json").write_text('{"complete":true}')
            (fake/"ledger.sqlite3.sha256").write_text("not-used")
            (root/"timing.json").write_text("DO NOT PARSE UNPAIRED HOLDOUT")
            out=root/"decision.json"
            cmd=["--baseline-dev",str(root/"none"),"--candidate-dev",str(root/"none"),
                 "--baseline-confirmation",str(root),"--candidate-confirmation",str(root/"missing"),
                 "--out",str(out)]
            p=subprocess.run([sys.executable,"-B",d.__file__,*cmd],capture_output=True,text=True)
            self.assertEqual(p.returncode,1,p.stderr)
            self.assertEqual(json.loads(out.read_text())["decision"],"pending")

    def test_exact_provider_receipt_fields_and_zero_local_stages(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)
            with contextlib.closing(sqlite3.connect(root/"receipts.sqlite3")) as db:
                db.executescript("CREATE TABLE proxy_calls(response_id,actual_model,status,input_tokens,output_tokens,"
                                 "upper_nanodollars,stage,arm,phase); CREATE TABLE routing(stage,invocation);")
                db.execute("INSERT INTO routing VALUES ('test','test-inv')")
                db.execute("INSERT INTO proxy_calls VALUES ('req',?,'settled',2,1,10,'test','wiki','solve')",(d.MODEL,))
                db.commit()
            phases={}
            data={}
            for p,lab in d.PHASES.items():
                n=int(p=="solve")
                phases[p]={"upper_nanodollars":10*n,"model_stages":n,"local_stages":1-n,"receipts":n,
                           "requests":n,"unresolved_sends":0,"models":[d.MODEL] if n else [],
                           "input_tokens":2*n,"output_tokens":n}
                data[lab]={"adapter_completed":1,"metrics":{"input_tokens":{"total":2*n},"output_tokens":{"total":n}}}
            report={"arms":{"wiki":{"cost":data}}}
            cost=d.receipt_cost(root,{"cost":{"wiki":phases}},None,report,"wiki")
            self.assertEqual(cost["total_upper_nanodollars"],10)
            self.assertEqual(cost["ingest"]["local_adapter_stages"],1)
            phases["solve"]["upper_nanodollars"]+=1
            with self.assertRaisesRegex(ValueError,"receipt sum"):
                d.receipt_cost(root,{"cost":{"wiki":phases}},None,report,"wiki")

    def test_decision_requires_both_split_conditions_and_verified_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); paths=[root/n for n in ("bd","cd","bc","cc")]
            for p in paths:
                p.mkdir()
                (p/"timing.json").write_text(json.dumps({"status":"complete","file_sha256":{"codex_adapter.py":"orig"}}))
            args=argparse.Namespace(baseline_dev=paths[0],candidate_dev=paths[1],baseline_confirmation=paths[2],
                                    candidate_confirmation=paths[3],raw_confirmation=None)
            for archive_ok,expected in [(True,"keep_candidate"),(False,"retain_baseline")]:
                def load(p,split,label,historical=False):
                    candidate=p in paths[1::2]
                    a=arm(60 if candidate else 100,10)
                    a["freeze"]={"candidate":"cand" if candidate else "old","files":{"old":"orig","cand":"new"},
                                 "baseline":{"ledger_sha256":"x"}}
                    return a
                with patch.object(d,"completed",return_value=True),patch.object(d,"load_arm",load), \
                     patch.object(d,"archive_gate",return_value={"pass":archive_ok}):
                    result=d.decision(args)
                self.assertEqual(result["decision"],expected)

if __name__=="__main__":
    unittest.main()
