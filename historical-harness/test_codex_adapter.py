"""Offline protocol qualification, not model evidence. Real binary, real MCP, real receipt relay."""
import json
from http.server import ThreadingHTTPServer
from pathlib import Path
import sys
import tempfile
from threading import Thread
import unittest

import httpx
from codex_adapter import run
from codex_surface import filter_request_tools, validate_output_item
from codex_tools import Stage
from governed_proxy import Handler, Relay


class OfflineProvider:
    def __init__(self, script):
        self.script, self.seen = script, []

    def count(self, body):
        return 10

    def infer(self, body, call):
        assert len(body["tools"]) == 1 and body["tools"][0]["name"] == "mcp__episode"
        assert body.get("reasoning",{}).get("effort") == "medium"
        self.seen.append(body)
        n = len(self.seen)
        step = self.script[n - 1]
        if step:
            name, args = step
            item = {"type":"function_call","id":"fc_"+call,"call_id":"call_"+call,"namespace":"mcp__episode",
                    "name":name,"arguments":json.dumps(args),"status":"completed"}
        else:
            item = {"type":"message","id":"msg_"+call,"role":"assistant","status":"completed",
                    "content":[{"type":"output_text","text":"Done.","annotations":[]}]}
        doc = {"id":"resp_"+call, "object":"response","model":"gpt-6-luna","status":"completed",
               "created_at":1780000000,"output":[item],"usage":{"input_tokens":10,"output_tokens":2,"total_tokens":12,
               "input_tokens_details":{"cached_tokens":0},"output_tokens_details":{"reasoning_tokens":0}}}
        events = [{"type":"response.created","response":{**doc,"output":[],"status":"in_progress"}},
                  {"type":"response.output_item.added","output_index":0,"item":dict(item,status="in_progress")},
                  {"type":"response.output_item.done","output_index":0,"item":item},
                  {"type":"response.completed","response":doc}]
        data="".join("event: "+e["type"]+"\ndata: "+json.dumps(e)+"\n\n" for e in events)
        return httpx.Response(200,headers={"Content-Type":"text/event-stream"},content=data)


class Budget:
    def try_reserve(self,*args,**kwargs): return 1
    def settle(self,*args,**kwargs): return 1
    def fail(self,*args,**kwargs): pass


class AdapterTest(unittest.TestCase):
    def fresh(self, phase, root, script):
        provider=OfflineProvider(script)
        host=ThreadingHTTPServer(("127.0.0.1",0), Handler)
        host.auth=b"Bearer local-fixture"
        host.relay=Relay(root/"fabricated-receipts.sqlite", provider,Budget(),ZeroDivisionError)
        thread=Thread(target=host.serve_forever,daemon=True);thread.start()
        packet=dict(protocol="wiki-memory-eval/1",phase=phase,arm="wiki",memory_dir="memory",work_dir="work",
                    prompt="offline integration fixture",index="memory/INDEX.md")
        if phase=="ingest": packet["history_file"]="session.txt"
        try:
            result=run(packet,root,"http://127.0.0.1:"+str(host.server_port),"local-fixture",evidence=root/"audit")
        except Exception:
            import sqlite3
            print(sqlite3.connect(root/"fabricated-receipts.sqlite").execute("SELECT status,error FROM proxy_calls").fetchall(),file=sys.stderr)
            print([json.loads(p.read_bytes()) for p in (root/"audit").glob("*.json")],file=sys.stderr)
            print(len(provider.seen),file=sys.stderr)
            raise
        finally:
            host.shutdown();host.server_close();thread.join()
        return result,provider

    def test_real_cli_uses_scoped_mcp_and_receipts(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            for n in ("memory","work"): (root/n).mkdir()
            (root/"memory/INDEX.md").write_text("fixture entry")
            (root/"session.txt").write_text("past public note")
            (root/"outside-secret").write_text("DO_NOT_INJECT_X91")
            result,writer=self.fresh("ingest", root,[("wiki_note",dict(title="Price",content="Use method C.")),None])
            self.assertEqual(result["metrics"]["tool_calls"],1)
            self.assertIn("Price",(root/"memory/INDEX.md").read_text())
            (root/"session.txt").unlink()
            result,reader=self.fresh("solve",root,[("read_file",dict(area="memory",path="[[10-Projects/evaluation/topics/Price]]")),
                                       ("ANSWER",dict(content='{"route":"C"}')),None])
            self.assertEqual(result["metrics"],dict(input_tokens=30,output_tokens=6,tool_calls=2,nonempty_memory_reads=1))
            self.assertEqual(json.loads((root/"work/answer.json").read_text()),{"route":"C"})
            self.assertNotIn("DO_NOT_INJECT_X91",json.dumps(writer.seen+reader.seen))
            self.assertNotIn("past public note",json.dumps(reader.seen))
            self.assertIn("Use method C.",json.dumps(reader.seen[-1]))
            self.assertNotIn("local-fixture",json.dumps(writer.seen+reader.seen))

    def test_disallowed_surfaces(self):
        with self.assertRaises(ValueError):
            filter_request_tools({"input":[{"type":"additional_tools","tools":[]}]})
        with self.assertRaises(ValueError):
            validate_output_item({"type":"function_call","name":"exec","namespace":"functions"},{"mcp__episode.ANSWER"})
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);(p/"memory").mkdir();(p/"work").mkdir()
            api=Stage(t,"solve",p/"audit")
            for name in ["/etc","../hidden","memory/../../hidden"]:
                with self.assertRaises(ValueError):
                    api.call("read_file",dict(area="memory",path=name))
            with self.assertRaises(ValueError):
                api.call("write_page",dict(path="INDEX.md",content="write denied"))


if __name__ == "__main__":
    unittest.main()
