"""Receipt alias, offline verification, and tamper tests with synthetic records."""
import copy
from pathlib import Path
import tempfile
import unittest

import export_evidence as audit
import judge
from test_judge import report


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        docs={"reference":report("mock-provider-original"), "candidate":report("mock-provider-candidate",250)}
        for family in ("travel","continuous"):
            docs["reference"]["projects"][family]["origin_kind"]="reused"
        result=judge.decide(docs)
        judge.write_report(self.root,result)
        self.rows=list(audit.receipts(docs))
        self.encoded=audit.csv_bytes(self.rows)
        sources={k:"a"*64 for k in ("sealed_outcomes_sha256","receipts_db_sha256","runtime_freeze_sha256","scenario_sha256")}
        self.p={"schema":"wiki-token-evidence/1","model":audit.MODEL,
                "decision_sha256":audit.file_sha(self.root/"decision.json"),
                "per_action_sha256":audit.file_sha(self.root/"per-action.csv"),
                "token_evidence_sha256":audit.sha(self.encoded),"validation_manifest_sha256":result["evaluation_manifest_sha256"],
                "conditions":{role:{"project_sources":{n:dict(sources,origin_kind=doc["projects"][n]["origin_kind"])
                                                        for n in audit.PROJECTS},
                                    "by_origin":audit.amount(iter(r for r in self.rows if r["condition"]==role))}
                              for role,doc in docs.items()}}

    def test_portable_recompute_and_anonymized_schema(self):
        stats=audit.verify(self.root,self.encoded,self.p)
        self.assertEqual(stats["physical_receipts"],52)
        self.assertEqual(stats["selected"],"candidate")
        self.assertNotIn(b"mock-provider",self.encoded)
        self.assertNotIn(b"/workspace",self.encoded)
        self.assertGreater(self.p["conditions"]["reference"]["by_origin"]["reused"]["requests"],0)
        self.assertEqual(set(self.rows[0]),set(audit.FIELDS))

    def test_r07_bundle_requires_the_separate_two_receipt_proofs(self):
        import json
        import judge_r07
        docs={r:report("provider-"+r) for r in ("reference","candidate","incumbent")}
        for d in docs.values():d["evaluation_manifest_sha256"]=judge_r07.FORM_SHA
        decision=judge.decide(docs)
        judge.write_report(self.root,decision)
        data=audit.csv_bytes(list(audit.receipts(docs)))
        data_rows=list(audit.receipts(docs))
        p=dict(self.p,validation_manifest_sha256=judge_r07.FORM_SHA,decision_sha256=audit.file_sha(self.root/"decision.json"),
               per_action_sha256=audit.file_sha(self.root/"per-action.csv"),token_evidence_sha256=audit.sha(data),conditions={})
        proof={"schema":"wiki-r07-double-feedback/1","evaluation_manifest_sha256":judge_r07.FORM_SHA,
               "binder_sha256":judge_r07.BINDER_SHA,"decision_sha256":p["decision_sha256"],"conditions":{}}
        for index,(role,d) in enumerate(docs.items()):
            seal=str(index+1)*64
            src={"sealed_outcomes_sha256":seal,"receipts_db_sha256":seal,"runtime_freeze_sha256":seal,
                 "scenario_sha256":seal,"origin_kind":"fresh"}
            p["conditions"][role]={"project_sources":{n:src for n in docs[role]["projects"]},
                                    "by_origin":audit.amount(r for r in data_rows if r["condition"]==role)}
            acts={a["event"]:a["position"] for a in d["projects"]["feedback"]["actions"]}
            proof["conditions"][role]=dict(arm="wiki",ledger_sha256=seal,valid_deliveries=4,provisional="wrong",
                effective="pass",public_receipt_matches=True,checks={key:dict(position=acts[key],chronology_verified=True,
                ingest_available=True,**{s:seal for s in judge_r07.DIGESTS}) for key in judge_r07.KEYS})
        with self.assertRaisesRegex(ValueError,"missing or mismatched R07"):
            audit.verify(self.root,data,p)
        side=self.root/judge_r07.FILENAME
        side.write_text(json.dumps(proof));p["feedback_proof_sha256"]=audit.file_sha(side)
        audit.verify(self.root,data,p)
        proof["conditions"]["reference"]["checks"]["transfer"]["chronology_verified"]=False
        side.write_text(json.dumps(proof));p["feedback_proof_sha256"]=audit.file_sha(side)
        with self.assertRaisesRegex(ValueError,"chronology"):
            audit.verify(self.root,data,p)

    def test_alias_stable_for_reuse_and_uses_both_identities(self):
        source=dict(call_id="example-a",response_id="example-b")
        self.assertEqual(audit.alias(source),audit.alias(dict(source)))
        self.assertNotEqual(audit.alias(source),audit.alias(dict(source,call_id="example-c")))
        self.assertTrue(audit.HEX.fullmatch(audit.alias(source)))

    def test_rejects_duplication_tokens_and_origins_even_after_rehash(self):
        for defect in ("duplicate","bad_count","wrong_origin","swapped_action","extra_field"):
            with self.subTest(defect=defect):
                r=copy.deepcopy(self.rows)
                if defect=="duplicate":r[0]["receipt_alias"]=r[1]["receipt_alias"]
                elif defect=="bad_count":r[0]["input_tokens"]+=1
                elif defect=="wrong_origin":r[0]["origin_kind"]="fresh"
                elif defect=="swapped_action":r[0]["event"]="other"
                data=audit.csv_bytes(r)
                if defect=="extra_field":data=data.replace(b"receipt_alias",b"unsafe_account_field",1)
                p=dict(self.p,token_evidence_sha256=audit.sha(data))
                with self.assertRaises(ValueError):
                    audit.verify(self.root,data,p)

    def test_does_not_fill_missing_token_subsets_with_zero(self):
        doc=report("fake")
        wire=doc["projects"]["continuous"]["actions"][0]["stages"][0]["receipts"][0]
        wire["cached_tokens"]=None
        with self.assertRaisesRegex(ValueError,"unknown receipt"):
            list(audit.receipts({"candidate":doc}))


if __name__=="__main__":
    unittest.main()
