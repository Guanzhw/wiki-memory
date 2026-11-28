"""Synthetic double-feedback checks. These tests never open a live R07 run."""
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import judge_r07 as audit
import export_evidence as evidence
import judge
import incumbent_reference as prior
from test_judge import report


class DoubleProofTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root=Path(t.name)
        self.binder=self.root/"binder.py"
        self.binder.write_text("test-only callback")
        self.form=self.root/"freeze.json"
        self.form.write_text(json.dumps({"extra_files":{"bind_receipt.py":audit.sha(self.binder)}}))
        self.patch1=patch.object(audit,"FORM_SHA",audit.sha(self.form));self.patch1.start();self.addCleanup(self.patch1.stop)
        self.patch2=patch.object(audit,"BINDER_SHA",audit.sha(self.binder));self.patch2.start();self.addCleanup(self.patch2.stop)
        self.docs={};self.samples={};self.decision={"evaluation_manifest_sha256":audit.FORM_SHA,"conditions":{},"rows":[]}
        self.seals={}
        for role in audit.ROLES:
            origin=self.root/role
            path=origin/"confirmation"/"ledger.sqlite3"
            path.parent.mkdir(parents=True)
            path.write_text(role)
            seal=audit.sha(path);self.seals[role]=seal
            acts=[dict(event=name,position=i,grade="pass",provisional_grade="wrong" if name=="diagnose" else "pass")
                  for i,name in enumerate(("before","transfer","exception","diagnose"),2)]
            self.docs[role]=dict(evaluation_manifest_sha256=audit.FORM_SHA,arm="wiki",split="confirmation",
                              projects={"feedback":dict(origin_kind="fresh",origin=str(origin),ledger_sha256=seal,actions=acts)})
            self.decision["conditions"][role]={}
            self.decision["rows"] += [dict(condition=role,project="feedback",**a) for a in acts]
            checks={a["event"]:dict(position=a["position"],chronology_verified=True,ingest_available=True,
                    **{k:seal for k in audit.DIGESTS}) for a in acts[:2]}
            self.samples[path]=dict(arm="wiki",ledger_sha256=seal,valid_deliveries=4,checks=checks,
                    provisional="wrong",effective="pass",public_receipt_matches=True)
        self.invoke=lambda _,path:copy.deepcopy(self.samples[path])

    def check_live(self):
        return audit.validate_live(self.docs,self.invoke,self.form,self.binder)

    def test_two_receipts_required_in_each_actual_arm(self):
        proof=self.check_live()
        doc={"schema":"wiki-r07-double-feedback/1","evaluation_manifest_sha256":audit.FORM_SHA,
             "binder_sha256":audit.BINDER_SHA,"decision_sha256":"a"*64,"conditions":proof}
        audit.verify_public(doc,self.decision,"a"*64,self.seals)
        for role in audit.ROLES:
            for key in audit.KEYS:
                changed=copy.deepcopy(doc)
                del changed["conditions"][role]["checks"][key]
                with self.subTest(role=role,key=key), self.assertRaises(ValueError):
                    audit.verify_public(changed,self.decision,"a"*64,self.seals)
        with self.assertRaisesRegex(ValueError,"changed"):
            audit.verify_public(doc,self.decision,"b"*64,self.seals)

    def test_live_rejects_retiming_missing_body_and_posthoc_score(self):
        path=next(iter(self.samples))
        for field,value in [("chronology_verified",False),("ingest_available",False),("observed_feedback_sha256",""),("position",2)]:
            bad=copy.deepcopy(self.samples)
            bad[path]["checks"]["transfer"][field]=value
            with patch.object(self,"samples",bad), self.assertRaises(ValueError):self.check_live()
        for k,val in (("effective","wrong"),("provisional","pass"),("arm","raw"),("valid_deliveries",3)):
            bad=copy.deepcopy(self.samples);bad[path][k]=val
            with patch.object(self,"samples",bad), self.assertRaises(ValueError):self.check_live()

    def test_donor_mix_tag_and_duplicate_ledger_rejected(self):
        bad=copy.deepcopy(self.docs)
        bad["candidate"]["projects"]["feedback"]=bad["reference"]["projects"]["feedback"]
        with patch.object(self,"docs",bad),self.assertRaisesRegex(ValueError,"ledger"):self.check_live()
        bad=copy.deepcopy(self.docs)
        bad["reference"]["projects"]["feedback"]["origin_kind"]="reused"
        with patch.object(self,"docs",bad),self.assertRaisesRegex(ValueError,"fresh"):self.check_live()
        self.binder.write_text("tampered")
        with self.assertRaisesRegex(ValueError,"form or binder"):self.check_live()

    def test_published_normal_decision_and_separate_file(self):
        normal={role:report("fixture-"+role,1000 if role=="reference" else 600 if role=="incumbent" else 500)
                for role in audit.ROLES}
        for role,doc in normal.items():
            doc["evaluation_manifest_sha256"]=audit.FORM_SHA
            feedback=doc["projects"]["feedback"]
            feedback.update({k:v for k,v in self.docs[role]["projects"]["feedback"].items() if k!="actions"})
            path=Path(feedback["origin"])/"confirmation"/"ledger.sqlite3"
            positions={a["event"]:a["position"] for a in feedback["actions"]}
            for key in audit.KEYS:self.samples[path]["checks"][key]["position"]=positions[key]
        validation=self.root/"validation/r07"
        validation.mkdir(parents=True)
        (validation/"freeze.json").write_bytes(self.form.read_bytes())
        (validation/"bind_receipt.py").write_bytes(self.binder.read_bytes())
        dest=self.root/"out"
        with patch.object(audit,"ROOT",self.root),patch.object(audit,"invoke_binder",self.invoke), \
             patch.object(judge,"verified",side_effect=lambda p,r:normal[r]), \
             patch.object(prior,"verified_incumbent",return_value=normal["incumbent"]):
            result=audit.publish("ref","candidate","parent",dest)
        expected=(json.dumps(judge.decide(normal),ensure_ascii=False,indent=2)+"\n").encode()
        self.assertEqual(expected,(dest/"decision.json").read_bytes())
        proof=json.loads((dest/audit.FILENAME).read_text())
        self.assertEqual(6,sum(len(v["checks"]) for v in proof["conditions"].values()))
        self.assertEqual(proof["decision_sha256"],audit.sha(dest/"decision.json"))
        self.assertEqual(result,judge.decide(normal))

    def test_subprocess_contract_and_exporter_pins(self):
        stub=self.root/"sample-binder.py"
        stub.write_text("import json,os,sys\nassert 'MODEL_CREDENTIAL_FIXTURE' not in os.environ\n"
                        "assert sys.argv[2:]==['--arm','wiki']\nprint(json.dumps({'valid': True}))")
        with patch.dict(os.environ,{"MODEL_CREDENTIAL_FIXTURE":"test"}):
            self.assertEqual(audit.invoke_binder(stub,self.root/"synthetic.db"),{"valid":True})
        self.assertEqual(evidence.R07_FORM,self.patch1.temp_original)


if __name__=="__main__":
    unittest.main()
