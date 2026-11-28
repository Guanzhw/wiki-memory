"""Read parity for optional R06 across exact-match, no-match and ambiguous histories."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import unittest

if __package__:
    from .test_adaptive_facade import MIRROR, SwitchingFixture, contents
    from .test_wiki_memory import ROOT, WikiMemory, packet
else:
    from test_adaptive_facade import MIRROR, SwitchingFixture, contents
    from test_wiki_memory import ROOT, WikiMemory, packet


def digest(data):
    return hashlib.sha256(data).hexdigest()


class RefFacadeTests(SwitchingFixture, unittest.TestCase):
    engine = "r06"
    adapter_folder = "ref_wiki"

    def check(self, session, files, branch):
        shutil.rmtree(self.work)
        self.work.mkdir()
        for key, data in files.items():
            (self.work/key).write_bytes(data)
        form = packet("solve")
        capture = {}
        out = self.root / f"read-{self.step}"
        self.step += 1
        persisted = contents(self.memory)
        queries = ("冰蓝", "Reading view", "55", "private-current-fragment", "exact input", "")

        def actor(body, root, spool):
            native = self.Stage(root, "solve", self.root / "tools.jsonl")
            names = json.loads(native.call("list_files", {"area":"memory"}))
            capture["index"] = native.index().read_text(encoding="utf-8")
            capture["tree"] = contents(root/"memory")
            capture["names"] = names
            capture["read"] = {k:native.call("read_file", {"area":"memory","path":k}) for k in names}
            capture["search"] = {q:json.loads(native.call("search_memory", {"query":q})) for q in queries}
            (spool/"stub.json").write_text('{"status":"ok"}')
            return {"status":"ok"}

        self.ref.candidate(form, self.stage, out, actor)
        proof = json.loads((out/"stub.json").read_bytes())
        actual = self.wiki.prepare(session, form["prompt"], files)
        self.assertEqual(actual["branch"], branch)
        self.assertEqual(actual["branch"], proof["ref_wiki"]["branch"])
        self.assertEqual(actual["records"], proof["ref_wiki"]["records"])
        self.assertEqual(actual["anchors"], proof["evidence_wiki"]["anchors"])
        self.assertEqual(actual.get("rendered_index_sha256",actual["index_sha256"]),proof["evidence_wiki"]["index_sha256"])
        self.assertEqual(actual["index"],capture["index"])
        self.assertEqual(self.wiki.list_files(session),capture["names"])
        for name, body in capture["read"].items():
            self.assertEqual(self.wiki.read("[["+name+"|read]]",session),body)
        for q, hits in capture["search"].items():
            self.assertEqual(self.wiki.search(q,session),hits)
        if branch == "refs":
            self.assertEqual(contents(self.wiki._snapshot(session)[0]),capture["tree"])
            self.assertEqual(self.wiki.read(MIRROR,session),persisted[MIRROR].decode())
        self.assertEqual(contents(self.wiki._snapshot()[0]),persisted)
        self.assertEqual(contents(self.memory),persisted)
        return actual

    def test_current_or_separate_earlier_record_triggers_only_exact_attachment_spans(self):
        self.check("empty",{},"r01")
        large = self.large.decode()
        past = {"past_task":"原件 · inspect lot 55", "past_inputs":{"蓝/large.csv":large,"copy.csv":large,"small":"no ref"},
                "own_submission":{"label":"冰蓝","count":0}, "observed_feedback":"follows old route"}
        raw = json.dumps(past,ensure_ascii=False,indent=2).replace("\n","\r\n").encode()
        receipt = self.ingest(raw)
        self.ingest(raw)
        source = receipt["source_path"]
        ordinary = self.check("A", {"almost.csv":self.large+b"\n"}, "r01")
        self.assertEqual(ordinary["records"],{})
        selected = self.check("B", {"renamed.csv":self.large,"today":b"private-current-fragment"}, "refs")
        row = selected["records"][source]
        self.assertEqual(row["original_sha256"],digest(raw))
        self.assertEqual(len(row["changes"]),2)
        view = bytearray(raw)
        for change in reversed(row["changes"]):
            span = raw[change["start_byte"]:change["end_byte"]]
            self.assertEqual(digest(span),change["original_json_value_sha256"])
            self.assertEqual(json.loads(span),large)
            self.assertTrue(change["matches_current_bytes"])
            self.assertEqual(change["distinct_prior_sources"], [1])
            self.assertEqual(change["input_sha256"],digest(self.large))
            view[change["start_byte"]:change["end_byte"]] = change["replacement"].encode()
        frozen, _ = self.wiki._snapshot("B")
        self.assertEqual((frozen/row["original_path"]).read_bytes(),raw)
        self.assertEqual((frozen/row["changes"][0]["input_path"]).read_bytes(),self.large)
        self.assertEqual((frozen/source).read_bytes(),bytes(view))
        self.assertEqual(row["reading_view_sha256"],digest(view))
        self.assertEqual(json.loads(view)["own_submission"],past["own_submission"])
        self.assertNotIn("private-current-fragment",selected["index"])
        self.assertEqual(self.wiki.search("private-current-fragment","B"),[])
        self.ingest(self.large)
        previous = self.check("C",{},"refs")
        ch = previous["records"][source]["changes"][0]
        self.assertEqual(ch["distinct_prior_sources"],[1,2])
        self.assertFalse(ch["matches_current_bytes"])
        self.assertEqual(self.wiki.read(source,"A"),raw.decode().replace("\r\n","\n"))
        self.assertNotIn(row["original_path"],self.wiki.list_files())
        reopened = WikiMemory(self.store,"workshop",engine="r06")
        self.assertEqual(reopened.list_files("B"),self.wiki.list_files("B"))
        self.assertEqual(reopened.read("INDEX.md","B"),selected["index"])
        self.assertEqual(WikiMemory(self.store,"other",engine="r06").list_files(),["INDEX.md"])

    def test_duplicate_input_name_keeps_original_and_cli_works_with_five_files(self):
        value = json.dumps(self.large.decode())
        raw = ('{"past_task":"Old action","own_submission":"done","past_inputs":{"x":'+value+',"x":'+value+'}}').encode()
        self.ingest(raw)
        self.check("ambiguous",{"current":self.large},"r01")
        self.assertEqual(digest((ROOT/"candidates/ref_wiki/adapter.py").read_bytes()),
                         "4351663a4d2249ca84a1f195b80eb33721091c2386229f227e3aded03ee56aff")
        moved = self.root / "package"
        for name in ("plugin/__init__.py","plugin/wiki_memory.py","candidates/ref_wiki/refs.py",
                     "candidates/evidence_wiki/evidence.py","candidates/source_wiki/source_wiki.py"):
            path = moved / name
            path.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(ROOT/name,path)
        cmd = [sys.executable,"-IB",str(moved/"plugin/wiki_memory.py"),"--store",str(self.store),
               "--project","workshop","--engine","r06"]
        env = {"HOME":str(self.root),"PATH":os.defpath}
        request = {"op":"read","ref":"INDEX.md","session":"ambiguous"}
        result = subprocess.run(cmd,cwd=self.root,env=env,input=json.dumps(request)+"\n",
                                text=True,capture_output=True,check=True)
        self.assertEqual(json.loads(result.stdout)["result"],self.wiki.read("INDEX.md","ambiguous"))
        with (moved/"candidates/ref_wiki/refs.py").open("ab") as f:
            f.write(b"\n# tampered")
        failed = subprocess.run(cmd,cwd=self.root,env=env,input="",text=True,capture_output=True)
        self.assertNotEqual(failed.returncode,0)
        self.assertIn("does not match its pin",failed.stderr)


if __name__ == "__main__":
    unittest.main()
