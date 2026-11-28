"""Offline provenance and receipts tests for a generic measured incumbent."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import incumbent_reference as inc
from test_judge import report


class IncumbentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.old = self.base/"old"; self.new = self.base/"new"
        self.old.mkdir(); self.new.mkdir()

    def test_tag_pins_actions_and_computation(self):
        doc = report("previous", 700)
        d = inc.judge.decide({"candidate":doc,"reference":report("original")})
        with patch.object(inc,"git",return_value=json.dumps(d).encode()):
            self.assertEqual(len(inc.bind_result(doc,"result/example","commit")),64)
            d["rows"][0]["ingest_input_tokens"]+=1
            with patch.object(inc,"git",return_value=json.dumps(d).encode()), self.assertRaisesRegex(ValueError,"tagged result"):
                inc.bind_result(doc,"result/example","commit")
        with self.assertRaises(ValueError):
            inc.tagged_commit("refs/heads/main")

    def test_requires_git_equality_and_keeps_budget_exception_separate(self):
        adapter=self.base/"candidates/agent.py";adapter.parent.mkdir();adapter.write_text("source")
        ev=self.base/"validation/old/eval";(ev/"episodes").mkdir(parents=True)
        uv=self.base/"validation/new/eval";(uv/"episodes").mkdir(parents=True)
        wrapper=self.base/inc.BUDGET_WRAPPER;wrapper.parent.mkdir();wrapper.write_text("budget only")
        whash=inc.wave.study.digest(wrapper)
        for root in (ev,uv):
            for basename in ("parallel.py","readback.py"):
                (root/"episodes"/basename).write_text(basename)
            (root.parent/"freeze.json").write_text(str(root))
        def snapshot(root,dest,include):
            files=[adapter,root/"episodes/parallel.py",root/"episodes/readback.py",root.parent/"freeze.json"]
            if include:
                files.append(wrapper)
            return dict(split="confirmation",model="gpt-6-luna",arms=["wiki"],transport="original-prepaid-api",
                        candidate=str(adapter),adapter_args=["--evidence-dir",str(dest/"stage-evidence")],
                        files={str(f):inc.wave.study.digest(f) for f in files}, eval_root=str(root),
                        eval_manifest_sha256=inc.wave.study.digest(root.parent/"freeze.json"),runner_sha256="r",
                        grader_sha256="g",stages_sha256="s")
        a,b=snapshot(ev,self.old,False),snapshot(uv,self.new,True)
        with patch.object(inc.wave,"HERE",self.base),patch.object(inc,"git",return_value=b"source"),patch.object(inc,"BUDGET_WRAPPER_SHA",whash):
            old,old_wrapper=inc.dependency_map(a,self.old,"oid")
            new,new_wrapper=inc.dependency_map(b,self.new,"oid")
            self.assertEqual(old,new);self.assertIsNone(old_wrapper);self.assertEqual(new_wrapper,whash)
            extension=self.base/inc.BUDGET_EXTENSION
            extension.write_text("next pinned accounting layer")
            ehash=inc.wave.study.digest(extension)
            with patch.object(inc,"BUDGET_EXTENSION_SHA",ehash):
                both=snapshot(uv,self.new,True)
                both["files"][str(extension)]=ehash
                self.assertEqual((new,new_wrapper),inc.dependency_map(both,self.new,"oid"))
                third=self.base/inc.LUNA_PRIOR_WRAPPER
                third.write_text("third audit")
                sha3=inc.wave.study.digest(third)
                with patch.object(inc,"LUNA_PRIOR_SHA",sha3):
                    trio=copy.deepcopy(both)
                    trio["files"][str(third)]=sha3
                    self.assertEqual((new,new_wrapper),inc.dependency_map(trio,self.new,"oid"))
                    for dep in (wrapper,extension):
                        broken=copy.deepcopy(trio)
                        del broken["files"][str(dep)]
                        with self.assertRaisesRegex(ValueError,"requires"):
                            inc.dependency_map(broken,self.new,"oid")
                    trio["files"][str(third)]="bad"
                    with self.assertRaisesRegex(ValueError,"Luna prior"):
                        inc.dependency_map(trio,self.new,"oid")
                    trio["files"][str(third)]=sha3
                    third.write_text("altered third layer")
                    with self.assertRaisesRegex(ValueError,"Luna prior"):
                        inc.dependency_map(trio,self.new,"oid")
                del both["files"][str(wrapper)]
                with self.assertRaisesRegex(ValueError,"requires its original"):
                    inc.dependency_map(both,self.new,"oid")
                both["files"][str(wrapper)]=whash
                both["files"][str(extension)]="bad"
                with self.assertRaisesRegex(ValueError,"budget extension"):
                    inc.dependency_map(both,self.new,"oid")
                both["files"][str(extension)]=ehash
                extension.write_text("changed bytes")
                with self.assertRaisesRegex(ValueError,"budget extension"):
                    inc.dependency_map(both,self.new,"oid")
            b["files"][str(wrapper)]="bad"
            with self.assertRaisesRegex(ValueError,"budget-only"):
                inc.dependency_map(b,self.new,"oid")
            b=snapshot(uv,self.new,True)
            b["files"][str(adapter)]="bad"
            with self.assertRaisesRegex(ValueError,"Git and frozen"):
                inc.dependency_map(b,self.new,"oid")
            b=snapshot(uv,self.new,True);b["adapter_args"][1]=str(self.old)
            with self.assertRaisesRegex(ValueError,"another run"):
                inc.dependency_map(b,self.new,"oid")

    def test_project_donors_and_reaudit(self):
        old=report("previous",700); fresh=report("current-parent",800)
        for name,p in old["projects"].items():
            p.update(origin=str(self.old),ledger_sha256="old-seal")
        for name,p in fresh["projects"].items():
            p.update(origin=str(self.new),ledger_sha256="new-seal")
        p=self.old/"effective-summary.json";p.write_text(json.dumps(old))
        new_cfg={"eval_root":"unused","eval_manifest_sha256":"new-form","files":{}}
        (self.old/"freeze.json").write_text('{"files":{}}');(self.new/"freeze.json").write_text(json.dumps(new_cfg))
        manifest={"scenarios":{k:v["fingerprint"] for k,v in old["projects"].items()}}
        def effective(projects,root,m,pin,kind,split):
            built=copy.deepcopy(old);built.update(projects=projects,evaluation_manifest_sha256=pin,kind=kind)
            # All differing input amounts in this synthetic family are in continuous.
            return built
        from contextlib import ExitStack
        with ExitStack() as stack:
            for obj,attr,value in ((inc,"tagged_commit","commit"),(inc,"bind_result","signed"),(inc.judge,"verified",old),
                                  (inc.wave,"validation",(self.new,manifest,"new-form")),
                                  (inc.wave,"inspect_wave",dict(projects={"feedback":fresh["projects"]["feedback"]},
                                                              config=new_cfg,ledger_sha256="new-seal"))):
                stack.enter_context(patch.object(obj,attr,return_value=value))
            borrowed=stack.enter_context(patch.object(inc.wave,"borrowed_inputs"))
            stack.enter_context(patch.object(inc.wave,"effective",side_effect=effective))
            dep=stack.enter_context(patch.object(inc,"dependency_map",return_value=({"d":"hash"},None)))
            path=self.base/"out";r=inc.export(self.old,"result/previous",self.new,path)
            self.assertEqual([x.args[-1] for x in borrowed.call_args_list],["continuous","travel"])
            self.assertEqual(r["projects"]["feedback"]["origin"],str(self.new))
            self.assertEqual(r["projects"]["travel"]["origin_kind"],"reused")
            self.assertEqual(inc.verified_incumbent(path),r)
            self.assertNotIn("budget_extension_sha256",r["prior"])
            ext=str(inc.wave.HERE/inc.BUDGET_EXTENSION)
            new_cfg["files"][ext]=inc.BUDGET_EXTENSION_SHA
            (self.new/"freeze.json").write_text(json.dumps(new_cfg))
            both=inc.build(self.old,"result/previous",self.new)
            self.assertEqual(both["prior"]["budget_extension_sha256"],
                             {"prior":None,"current":inc.BUDGET_EXTENSION_SHA})
            self.assertEqual(both["prior"]["runtime_sha256"],r["prior"]["runtime_sha256"])
            self.assertNotIn("luna_prior_wrapper_sha256",both["prior"])
            key3=str(inc.wave.HERE/inc.LUNA_PRIOR_WRAPPER)
            new_cfg["files"][key3]=inc.LUNA_PRIOR_SHA
            (self.new/"freeze.json").write_text(json.dumps(new_cfg))
            trio=inc.build(self.old,"result/previous",self.new)
            self.assertEqual(trio["prior"]["luna_prior_wrapper_sha256"],{"prior":None,"current":inc.LUNA_PRIOR_SHA})
            self.assertEqual(trio["prior"]["runtime_sha256"],both["prior"]["runtime_sha256"])
            del new_cfg["files"][key3]
            (self.new/"freeze.json").write_text(json.dumps(new_cfg))
            (self.old/"freeze.json").write_text(json.dumps({"files":{key3:inc.LUNA_PRIOR_SHA}}))
            with self.assertRaisesRegex(ValueError,"previous Luna prior wrapper"):
                inc.build(self.old,"result/previous",self.new)
            (self.old/"freeze.json").write_text('{"files":{}}')
            del new_cfg["files"][ext]
            (self.new/"freeze.json").write_text(json.dumps(new_cfg))
            (self.old/"freeze.json").write_text(json.dumps({"files":{ext:inc.BUDGET_EXTENSION_SHA}}))
            with self.assertRaisesRegex(ValueError,"previous budget extension missing"):
                inc.build(self.old,"result/previous",self.new)
            (self.old/"freeze.json").write_text('{"files":{}}')
            changed=copy.deepcopy(r);changed["prior"]["commit"]="other"
            (path/"incumbent.json").write_text(json.dumps(changed))
            with self.assertRaisesRegex(ValueError,"differs from Git"):
                inc.verified_incumbent(path)
            dep.side_effect=[({"d":"hash"},None),({"d":"changed"},None)]
            with self.assertRaisesRegex(ValueError,"implementation"):
                inc.build(self.old,"result/previous",self.new)

    def test_selection_preserves_original_as_denominator(self):
        # Shared physical IDs across the two supposed implementations must fail.
        with self.assertRaisesRegex(ValueError,"physical receipt"):
            inc.judge.decide({"reference":report("original"),"candidate":report("same"),"incumbent":report("same")})
        r=inc.judge.decide({"reference":report("original",1000),"candidate":report("child",280,wrong={("travel","1")}),
                           "incumbent":report("parent",500)})
        self.assertEqual(r["selected"],"incumbent")
        self.assertEqual(r["original_wiki_tokens"],1000)
        self.assertFalse(r["goal_met"])


if __name__=="__main__":
    unittest.main()
