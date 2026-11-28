"""No provider traffic; the real runner and CLI use a loopback-only scripted transport."""
import argparse
import contextlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import hashlib
import http.client
import threading
import time
import study
from test_codex_adapter import OfflineProvider,Budget


class Provider(OfflineProvider):
    def __init__(self):
        super().__init__([])
    def infer(self,body,call):
        solve=any(x.get("name")=="ANSWER" for t in body["tools"] for x in t.get("tools",[]))
        answered=any(x.get("type")=="function_call" and x.get("name")=="ANSWER" for x in body["input"])
        self.script.append(("ANSWER",{"content":"{}"}) if solve and not answered else None)
        return super().infer(body,call)


class Tests(unittest.TestCase):
    def test_wave_and_resume(self):
        with tempfile.TemporaryDirectory() as t:
            out=Path(t)/"dev-wave"
            candidate=study.HERE/"candidates/source_wiki/adapter.py"
            args=study.parse(["--out",str(out),"--scenario","feedback","--adapter",str(candidate)])
            provider=Provider();budget=Budget()
            real=study.execute(args,(provider,budget))
            self.assertEqual(real["errors"],[],real)
            self.assertEqual(real["status"],"complete")
            self.assertEqual(real["cost"]["wiki"]["ingest"]["local_stages"],3)
            self.assertGreater(real["receipt_count"],0)
            paid=len(provider.seen)
            args.resume=True
            again=study.execute(args,(provider,budget))
            self.assertEqual(again,real)
            self.assertEqual(len(provider.seen),paid)
            frozen=json.loads((out/"freeze.json").read_bytes())
            frozen["host"]="changed"
            (out/"freeze.json").write_text(json.dumps(frozen))
            with self.assertRaisesRegex(ValueError,"frozen|changed"):
                study.execute(args,(provider,budget))
            self.assertEqual(len(provider.seen),paid)


    def test_two_wave_routes_never_cross(self):
        wave_a="a"*32; wave_b="b"*32
        def init(out, key, w):
            out.mkdir()
            server=study.serve(out,Provider(),Budget(),ZeroDivisionError)
            with study.db_at(out/"receipts.sqlite3") as db:
                db.execute("INSERT INTO invocations(id,auth_sha,arm,phase,entered,status,packet_sha,memory_before,work_before) "
                           "VALUES(?,?,'wiki','solve',1,'started','fixture','{}','{}')",
                           (w,hashlib.sha256(key.encode()).hexdigest()))
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            return server,thread
        def get(server, key, stage):
            connection=http.client.HTTPConnection("127.0.0.1",server.server_port)
            connection.request("GET",f"/stage/{stage}/wiki/solve/v1/receipts",headers={"Authorization":"Bearer "+key})
            res=connection.getresponse();res.read();connection.close();return res.status
        with tempfile.TemporaryDirectory() as t:
            a,at=init(Path(t)/"a","token-a",wave_a)
            b,bt=init(Path(t)/"b","token-b",wave_b)
            try:
                self.assertEqual(get(a,"token-a",wave_a),200)
                self.assertEqual(get(b,"token-a",wave_a),403)
                self.assertEqual(get(b,"token-b",wave_b),200)
                self.assertEqual(get(b,"token-b",wave_a),403)
                for path,id in (("a",wave_a),("b",wave_b)):
                    with study.db_at(Path(t)/path/"receipts.sqlite3",True) as db:
                        self.assertEqual([tuple(x) for x in db.execute("SELECT * FROM routing")],[(id,id)])
            finally:
                for server,thread in ((a,at),(b,bt)):
                    server.shutdown();server.server_close();thread.join()

    def test_ambiguous_failed_stage_is_never_replayed(self):
        import httpx
        class Down(Provider):
            def infer(self,body,call):
                self.seen.append(body)
                return httpx.Response(503, json={"error":{"code":"service_unavailable"}})
        with tempfile.TemporaryDirectory() as t:
            provider=Down()
            out=Path(t)/"interrupted"
            args=study.parse(["--out",str(out),"--scenario","feedback","--arms","none"])
            initial=study.execute(args,(provider,Budget()))
            self.assertEqual(initial["status"],"incomplete")
            count=len(provider.seen)
            self.assertEqual(count,1)
            args.resume=True
            later=study.execute(args,(provider,Budget()))
            self.assertEqual(later["status"],"incomplete")
            self.assertEqual(len(provider.seen),count)


if __name__=="__main__":
    unittest.main()
