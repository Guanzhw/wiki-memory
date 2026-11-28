"""Synthetic tests of composite provenance. No real candidate, new task, or endpoint is opened."""
from contextlib import ExitStack
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import parent_reference as parent


class ParentTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        base = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.source = base / "src"
        self.source.mkdir()
        self.hashes = {}
        for name in ("adapter.py","source_wiki.py"):
            p = self.source / name
            p.write_text(name)
            self.hashes[name] = parent.wave.study.digest(p)
        self.donor, self.fresh, self.out = base/"donor", base/"fresh", base/"out"
        for loc in (self.donor, self.fresh):
            loc.mkdir()
        for key, value in (("SOURCE",self.source),("FROZEN_CODE",self.hashes),("DONOR",self.donor)):
            self.stack.enter_context(patch.object(parent,key,value))
        def audit(loc, families, seal):
            return {"projects": {n: {"fingerprint":n, "origin":str(loc)} for n in families},
                    "ledger_sha256":seal, "config":{"candidate":str(self.source/"adapter.py"),"arms":["wiki"],
                    "model":"gpt-6-luna","transport":"original-prepaid-api","split":"confirmation",
                    "files":{str(self.source/k):v for k,v in self.hashes.items()},
                    "adapter_args":["--evidence-dir",str(loc/"stage-evidence")],"eval_manifest_sha256":"pin"}}
        self.new = audit(self.fresh, ["feedback"], "new-seal")
        self.old = audit(self.donor, list(parent.judge.FAMILIES), parent.DONOR_LEDGER)
        (self.fresh / "freeze.json").write_text(json.dumps({"eval_root":"fake-eval"}))
        manifest={"scenarios":{name:name for name in parent.judge.FAMILIES}}
        self.stack.enter_context(patch.object(parent.wave,"validation",return_value=(base,manifest,"pin")))
        self.inspect = self.stack.enter_context(patch.object(parent.wave,"inspect_wave",
                side_effect=lambda p,s,r: copy.deepcopy(self.old if p==self.donor else self.new)))
        self.borrowed = self.stack.enter_context(patch.object(parent.wave,"borrowed_inputs"))
        self.stack.enter_context(patch.object(parent.wave,"effective",
                side_effect=lambda projects,root,m,pin,kind,split: {"projects":projects,"kind":kind,"status":"complete"}))
        self.stack.enter_context(patch.object(parent.judge,"inspect"))

    def test_separate_families_rebuilds_each_time(self):
        result = parent.export(self.fresh,self.out)
        self.assertEqual(parent.verified_parent(self.out),result)
        self.assertEqual(self.inspect.call_count,4)
        self.assertEqual(result["projects"]["travel"]["origin_kind"],"reused")
        self.assertEqual(result["projects"]["feedback"]["origin_kind"],"fresh")
        self.assertEqual([x.args[-1] for x in self.borrowed.call_args_list],["continuous","travel"]*2)

    def test_tampered_export(self):
        saved = parent.export(self.fresh,self.out)
        saved["projects"]["continuous"]["origin_kind"]="fresh"
        (self.out/"parent.json").write_text(json.dumps(saved))
        with self.assertRaisesRegex(ValueError,"audited origins"):
            parent.verified_parent(self.out)

    def test_source_identity_and_args(self):
        for key, val in (("candidate",str(self.source/"copy.py")),("model","another"),("arms",["raw"]),
                         ("adapter_args",[]),("files",{})):
            with self.subTest(key=key):
                cfg=dict(self.new["config"]);cfg[key]=val
                with self.assertRaises(ValueError):
                    parent.same_parent(dict(self.new,config=cfg),self.fresh)
        (self.source/"adapter.py").write_text("changed")
        with self.assertRaisesRegex(ValueError,"installed"):
            parent.build(self.fresh)

    def test_wrong_donor_or_new_form(self):
        self.old["ledger_sha256"]="other"
        with self.assertRaisesRegex(ValueError,"donor seal"):
            parent.build(self.fresh)
        self.old["ledger_sha256"]=parent.DONOR_LEDGER
        self.new["config"]["eval_manifest_sha256"]="other"
        with self.assertRaisesRegex(ValueError,"fresh feedback-only"):
            parent.build(self.fresh)
        self.new["config"]["eval_manifest_sha256"]="pin"
        self.new["projects"]["travel"]={"fingerprint":"travel"}
        with self.assertRaisesRegex(ValueError,"feedback-only"):
            parent.build(self.fresh)


if __name__ == "__main__":
    unittest.main()
