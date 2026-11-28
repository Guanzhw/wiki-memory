import concurrent.futures
import contextlib
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
import uuid
from urllib.request import Request, ProxyHandler, build_opener
from urllib.error import HTTPError

import httpx

import governed_proxy as gp


class Busy(Exception):
    pass


class FakeBudget:
    def __init__(self):
        self.log = []
    def try_reserve(self, id_, model, count, max_output_tokens, request_hash):
        self.log.append(("reserve",id_,model,count,max_output_tokens))
        return count+max_output_tokens
    def settle(self,id_,response,model,input_tokens,output_tokens,cached_tokens):
        self.log.append(("settle",id_,response,model,input_tokens,output_tokens,cached_tokens))
        return input_tokens*125+output_tokens*500
    def fail(self,id_,label,definitely_unsent):
        self.log.append(("fail",id_,definitely_unsent))


def request():
    return {"model":gp.MODEL, "stream":True, "input":[{"role":"user","content":"public packet"}],
            "tools":[{"type":"web_search"},{"type":"namespace","name":"mcp__episode","tools":[
                {"type":"function","name":"ANSWER","parameters":{"type":"object"}}]}],
            "include":["reasoning.encrypted_content"]}


def stream_data(rid="r_fx", dangerous=False):
    item={"type":"function_call","call_id":"c1","id":"fc1","name":"ANSWER",
          "namespace":"mcp__episode","arguments":'{"ok":true}',"status":"completed"}
    thought={"type":"reasoning","id":"r1","encrypted_content":"opaque-fixture","summary":[]}
    if dangerous:
        item.update(type="web_search_call")
    doc={"object":"response","id":rid,"model":gp.MODEL,"service_tier":"default","status":"completed",
         "output":[thought,item],"usage":{"input_tokens":50,"output_tokens":23,
                 "input_tokens_details":{"cached_tokens":10},"output_tokens_details":{"reasoning_tokens":5}}}
    events=[{"type":"response.created","response":{"id":rid}},
            {"type":"response.output_item.added","item":thought},
            {"type":"response.output_item.done","item":thought},
            {"type":"response.output_item.added","item":item},
            {"type":"response.function_call_arguments.delta","delta":"{}"},
            {"type":"response.output_item.done","item":item},
            {"type":"response.completed","response":doc}]
    return b":keepalive\r\n\r\n"+b"".join(
        b"event: "+e["type"].encode()+b"\r\ndata: "+gp.dumps(e)+b"\r\n\r\n" for e in events)


@contextlib.contextmanager
def listen(relay):
    with gp.ThreadingHTTPServer(("127.0.0.1",0),gp.Handler) as srv:
        srv.relay=relay
        srv.auth=b"Bearer local-fixture"
        thread=threading.Thread(target=srv.serve_forever)
        thread.start()
        try:
            yield f"http://127.0.0.1:{srv.server_port}"
        finally:
            srv.shutdown()
            thread.join()


class ProxyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.budget=FakeBudget()
        self.requests=[]
        self.ledger=Path(self.tmp.name)/"fixture.sqlite"
        self.bad=None
        def serve(req):
            self.requests.append(req)
            if str(req.url)==gp.COUNT:
                return httpx.Response(200,json={"object":"response.input_tokens","input_tokens":50})
            if self.bad=="denial":
                return httpx.Response(429,json={"error":{"code":"insufficient_quota",
                                                       "message":"secret text not for ledger"}})
            raw=stream_data(dangerous=self.bad=="badtool")
            if self.bad=="truncated":
                raw=b'data: {"type":"response.created"}\n\n'
            return httpx.Response(200, content=raw,headers={"content-type":"text/event-stream",
                                                       "x-request-id":"req_fixture"})
        self.transport=httpx.MockTransport(serve)
        self.relay=gp.Relay(self.ledger,gp.OpenAI("provider-fixture",self.transport),
                            self.budget,Busy)
        self.stage=uuid.uuid4().hex

    def test_official_count_full_output_and_sse_byte_equivalence(self):
        body=request()
        body["input"].append({"type":"function_call_output","call_id":"call","output":"actual tool output"})
        kind,raw=self.relay.handle(self.stage,"wiki","ingest",body)
        self.assertEqual(kind,"text/event-stream")
        self.assertEqual(raw,stream_data())
        self.assertEqual([str(r.url) for r in self.requests],[gp.COUNT,gp.RESPONSES])
        sent=json.loads(self.requests[1].content); counted=json.loads(self.requests[0].content)
        self.assertFalse(sent["store"])
        self.assertEqual(sent["service_tier"],"default")
        self.assertNotIn("max_output_tokens",sent)
        self.assertEqual(self.budget.log[0][-1],128000)
        self.assertEqual([t["type"] for t in sent["tools"]],["namespace"])
        self.assertEqual(counted,{k:v for k,v in sent.items() if k in gp.COUNT_FIELDS})
        self.assertEqual(sent["input"],body["input"])
        self.assertEqual(self.requests[0].headers["Authorization"],"Bearer provider-fixture")
        self.assertEqual(self.requests[1].headers["Authorization"],"Bearer provider-fixture")
        proof=self.relay.journal.receipts(self.stage,"wiki","ingest")
        self.assertEqual(proof["totals"],{"input_tokens":50,"output_tokens":23,"cached_tokens":10,
                                          "reasoning_tokens":5,"upper_nanodollars":17750})
        self.assertEqual(proof["receipts"][0]["status"],"settled")
        self.assertEqual(proof["receipts"][0]["actual_model"],gp.MODEL)
        self.assertEqual(proof["receipts"][0]["upstream_request_id"],"req_fixture")
        self.assertEqual(self.relay.journal.receipts(self.stage,"wiki","solve")["receipt_count"],0)
        self.assertNotIn(b"provider-fixture",self.ledger.read_bytes())

    def test_duplicate_body_does_not_replay(self):
        self.relay.handle(self.stage,"raw","solve",request())
        with self.assertRaises(gp.Rejected):
            self.relay.handle(self.stage,"raw","solve",request())
        self.assertEqual(len(self.requests),2)

    def test_billed_forbidden_tool_is_recorded_but_never_delivered(self):
        self.bad="badtool"
        with self.assertRaises(gp.Rejected):
            self.relay.handle(self.stage,"none","solve",request())
        row=self.relay.journal.receipts(self.stage,"none","solve")["calls"][0]
        self.assertEqual(row["status"],"settled_rejected")
        self.assertEqual(row["upper_nanodollars"],17750)
        self.assertEqual(self.budget.log[-1][0],"settle")

    def test_first_failure_prevents_multiple_spends_and_retains_unknown(self):
        self.bad="denial"
        with concurrent.futures.ThreadPoolExecutor(max_workers=9) as pool:
            jobs=[pool.submit(self.relay.handle,uuid.uuid4().hex,"raw","solve",request()) for _ in range(9)]
            for f in jobs:
                self.assertIsInstance(f.exception(),gp.Rejected)
        self.assertEqual(len(self.requests),2)
        self.assertEqual(self.budget.log[-1][-1],False)
        with sqlite3.connect(self.ledger) as db:
            row=db.execute("SELECT status,error,actual_model FROM proxy_calls WHERE sent_at IS NOT NULL").fetchone()
        self.assertEqual(row,("unknown","inference_http_429_insufficient_quota",None))
        self.assertNotIn(b"secret text",self.ledger.read_bytes())

    def test_truncated_sse_freezes_full_reserve(self):
        self.bad="truncated"
        with self.assertRaises(gp.Rejected):
            self.relay.handle(self.stage,"raw","solve",request())
        self.assertEqual(self.budget.log[-1],("fail",self.budget.log[0][1],False))
        self.assertEqual(self.relay.journal.receipts(self.stage,"raw","solve")["receipt_count"],0)

    def test_unsupported_input_never_sent_and_unavailable_to_future_threads(self):
        body=request()
        body["input"].append({"type":"additional_tools","tools":[]})
        with self.assertRaises(gp.Rejected):
            self.relay.handle(self.stage,"none","solve",body)
        self.assertFalse(self.requests)
        self.assertFalse(self.budget.log)
        row=self.relay.journal.receipts(self.stage,"none","solve")["calls"][0]
        self.assertEqual(row["status"],"pre_send_error")
        self.assertIsNone(row["sent_at"])

    def test_local_http_auth_and_actual_proof_endpoint(self):
        noop=build_opener(ProxyHandler({}))
        with listen(self.relay) as root:
            path=f"{root}/stage/{self.stage}/none/solve/v1"
            with self.assertRaises(HTTPError) as err:
                noop.open(Request(path+"/responses",data=gp.dumps(request())))
            self.assertEqual(err.exception.code,401)
            with noop.open(Request(path+"/responses",data=gp.dumps(request()),
                              headers={"Authorization":"Bearer local-fixture"})) as rep:
                self.assertEqual(rep.read(),stream_data())
            with noop.open(Request(path+"/receipts",headers={"Authorization":"Bearer local-fixture"})) as rep:
                ledger=json.load(rep)
            self.assertEqual(ledger["receipt_count"],1)
            self.assertEqual(ledger["calls"],ledger["receipts"])


if __name__=="__main__":
    unittest.main()
