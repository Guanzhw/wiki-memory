import contextlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import cache_reconcile as cr


class ReconciliationTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        folder=Path(self.tmp.name)
        self.path=folder/"guard.sqlite3"
        self.old=folder/"legacy.sqlite3"
        self.source=folder/"physical.sqlite3"
        self.base=cr.guard_module()
        with contextlib.closing(sqlite3.connect(self.old)) as db:
            db.execute("create table wire(stage,event,detail,invocation)")
            # Four prior unknown dispatches, counted at their original reserves.
            for ordinal in range(4):
                db.execute("insert into wire values(?,?,?,?)",("old"+str(ordinal),"dispatch",
                           json.dumps({"nanodollars":3000000000}),"attempt"))
            db.commit()
        self.raw=self.base.Budget(self.path,self.old)
        self.addCleanup(self.raw.close)
        with contextlib.closing(sqlite3.connect(self.source)) as db:
            db.execute("""create table proxy_calls(call_id,response_id,actual_model,input_tokens,cached_tokens,
                       output_tokens,upper_nanodollars,sha,upstream_request_id,status)""")
            for i, (inp,hit,out) in enumerate(((1000,990,10),(400,390,12))):
                ident="c"+str(i)
                req=str(i)*64
                self.raw.reserve(ident,self.base.MODEL,inp,100,req)
                value=self.raw.settle(ident,"resp"+str(i),self.base.MODEL,inp,out,hit)
                db.execute("insert into proxy_calls values(?,?,?,?,?,?,?,?,?,?)",
                           (ident,"resp"+str(i),self.base.MODEL,inp,hit,out,value,req,"req"+str(i),"settled"))
            db.commit()
        with cr.database(self.path) as db:
            rows=db.execute("select "+cr.COLUMNS+" from sends order by id").fetchall()
            cutoff=db.execute("select max(ended) from sends").fetchone()[0]
            history=db.execute("select upper_nanos,proof from history").fetchone()
        self.proof=cr.Evidence(cutoff,cr.digest(rows),cr.aggregate(rows),((self.source,2),),history)

    def record(self,action="apply"):
        return cr.record(action,self.path,self.proof,self.base)

    def fresh(self):
        return cr.calibrated_class(self.base,self.path,self.proof,old_ledger=self.old)()

    def original_rows(self):
        with cr.database(self.path) as db:
            return (db.execute("select * from sends order by id").fetchall(),db.execute("select * from history").fetchall())

    def test_verify_alone_never_activates(self):
        before=self.original_rows()
        report=cr.verify(self.path,self.proof)
        self.assertEqual(report["state"],"unapplied")
        self.assertEqual(report["reduction_nanos"],156200)
        self.assertFalse(self.path.with_name(self.path.name+".cache917.lock").exists())
        self.assertEqual(self.original_rows(),before)

    def test_no_double_apply_concurrent(self):
        def attempt(_):
            try:
                return self.record()["state"]
            except (cr.ReconciliationError,BlockingIOError):
                return "rejected"
        with ThreadPoolExecutor(2) as jobs:
            self.assertCountEqual(jobs.map(attempt,range(2)),["active","rejected"])
        with self.assertRaises(cr.ReconciliationError):
            self.record()

    def test_rollback_is_append_only_and_never_reapplies(self):
        baseline=self.original_rows()
        self.record()
        with contextlib.closing(self.fresh()) as active:
            self.assertEqual(active.status()["historical_upper_nanos"],12000000000)
            with self.assertRaises(BlockingIOError):
                self.record("revoke")
        self.assertEqual(self.record("revoke")["state"],"revoked")
        self.assertEqual(self.original_rows(),baseline)
        with self.assertRaises(cr.ReconciliationError): self.fresh()
        with self.assertRaises(cr.ReconciliationError): self.record()
        with cr.database(self.path) as db:
            self.assertEqual(db.execute("select action from "+cr.TABLE+" order by seq").fetchall(),[("apply",),("revoke",)])

    def test_disagreement_or_missing_receipts_never_creates_audit(self):
        with contextlib.closing(sqlite3.connect(self.source)) as db:
            db.execute("update proxy_calls set cached_tokens=cached_tokens-1 where call_id='c1'")
            db.commit()
        with self.assertRaisesRegex(cr.ReconciliationError,"conflicting"): self.record()
        with contextlib.closing(sqlite3.connect(self.source)) as db:
            db.execute("delete from proxy_calls where call_id='c1'")
            db.commit()
        with self.assertRaisesRegex(cr.ReconciliationError,"coverage"): self.record()
        with cr.database(self.path) as db:
            self.assertEqual(db.execute("select name from sqlite_master where name=?",(cr.TABLE,)).fetchall(),[])

    def test_rejects_wrong_hash_duplicate_and_proof(self):
        with self.assertRaisesRegex(cr.ReconciliationError,"SHA256"):
            cr.verify(self.path,replace(self.proof,pin="a"*64))
        with self.assertRaisesRegex(cr.ReconciliationError,"duplicate"):
            cr.verify(self.path,replace(self.proof,sources=self.proof.sources*2))
        with self.assertRaisesRegex(cr.ReconciliationError,"base historical"):
            cr.verify(self.path,replace(self.proof,history=(0,"different")))
        with self.assertRaisesRegex(cr.ReconciliationError,"repricing"):
            cr.verify(self.path,replace(self.proof,totals=(0,)*7))

    def test_future_requests_and_unknown_reserves_keep_raw_rates_and_tokens(self):
        pinned=self.original_rows()
        self.record()
        with contextlib.closing(self.fresh()) as guard:
            self.assertEqual(guard.status()["free_nanos"]-self.raw.status()["free_nanos"],156200)
            inv=guard.reserve("new",self.base.MODEL,300,128000,"b"*64)
            self.assertEqual(inv,self.base.upper(300,128000))
            self.assertEqual(self.raw.status()["held_nanos"],inv)
            self.assertEqual(guard.settle("new","resp-new",self.base.MODEL,300,10,299),self.base.upper(300,10))
            guard.reserve("uncertain",self.base.MODEL,100,128000,"c"*64)
            guard.fail("uncertain","no final response")
            with self.assertRaises(self.base.BudgetFrozen):
                guard.reserve("next",self.base.MODEL,1,10,"d"*64)
        with cr.database(self.path) as db:
            self.assertEqual(db.execute("select * from sends where id in ('c0','c1') order by id").fetchall(),pinned[0])
            self.assertEqual(db.execute("select sum(actual_input),sum(actual_output) from sends where status='settled'").fetchone(),(1700,32))
            self.assertEqual(db.execute("select held_nanos,status from sends where id='uncertain'").fetchone(),(self.base.upper(100,128000),"unknown"))
        self.assertEqual(cr.verify(self.path,self.proof)["responses"],2)

    def test_cannot_revoke_if_used_and_shared_credit_is_single(self):
        self.record()
        with contextlib.closing(self.fresh()) as one, contextlib.closing(self.fresh()) as two:
            initial=self.raw.status()["historical_upper_nanos"]+self.raw.status()["settled_upper_nanos"]
            limit=initial+300
            with patch.object(self.base,"LIMIT",limit):
                with self.assertRaises(self.base.BudgetExhausted): self.raw.reserve("raw",self.base.MODEL,0,100,"")
                one.reserve("uses",self.base.MODEL,1000,10,"d"*64)
                with self.assertRaises(self.base.CapacityBusy): two.reserve("loses",self.base.MODEL,1000,10,"e"*64)
                one.settle("uses","rnew",self.base.MODEL,1000,10,999)
        with patch.object(self.base,"LIMIT",limit), self.assertRaisesRegex(cr.ReconciliationError,"encumbered"):
            self.record("revoke")
        self.assertEqual(cr.verify(self.path,self.proof)["state"],"active")

    def test_forward_guard_preserves_default_rates_and_never_reads_text_as_cache_options(self):
        cr.check_forward_price({"input":[{"content":[{"type":"input_text","text":"use ttl 12h"}]}]})
        cr.check_forward_price({"input":[{"content":[{"type":"input_text","prompt_cache_breakpoint":{"ttl":"30m"}}]}]})
        for data in ({"prompt_cache_options":{"ttl":"12h"}},
                     {"input":[{"prompt_cache_breakpoint":{"ttl":"12h"}}]},
                     {"input":[{"content":[{"prompt_cache_breakpoint":{"ttl":"12h"}}]}]}):
            with self.assertRaisesRegex(cr.ReconciliationError,"cache-write price"):
                cr.check_forward_price(data)

    def test_wave_entry_binds_same_budget_and_freezes_wrapper_offline(self):
        # Instantiate the wired class in the fake wave entry point, intercepting the
        # caller before any paid host is initialized or any provider key is read.
        self.record()
        kwargs=cr.calibrated_class(self.base,self.path,self.proof,old_ledger=self.old)
        original_sys_path=sys.path.copy()
        self.addCleanup(lambda:sys.path.__setitem__(slice(None),original_sys_path))
        sys.path.insert(0,str(cr.FAST))
        import governed_proxy
        with patch.dict(sys.modules),patch.object(sys,"argv",["cache_reconcile.py"]),patch.object(governed_proxy,"OpenAI",governed_proxy.OpenAI), \
             patch.object(cr,"legacy_check"),patch.object(cr,"verify",wraps=cr.verify) as verify, \
             patch.object(cr,"calibrated_class",return_value=kwargs),patch.object(cr.runpy,"run_path") as wave:
            original_verify=verify._mock_wraps
            verify.side_effect=lambda *args: original_verify(self.path,self.proof) if not args else original_verify(*args)
            def launched(script,run_name):
                self.assertEqual(Path(script),cr.ROOT/"run_wave.py")
                self.assertEqual(run_name,"__main__")
                self.assertEqual(sys.argv[-2:],["--dependency",str(Path(cr.__file__).resolve())])
                from budget import Budget
                with contextlib.closing(Budget()) as guard:
                    self.assertEqual(guard.status()["settled_repricing_reduction_nanos"],156200)
                self.assertEqual(governed_proxy.OpenAI.__name__,"OriginalRatesOnly")
            wave.side_effect=launched
            cr.cli(["wave","run","--split","dev"])
            wave.assert_called_once()

    def test_expiry_remains_enforced(self):
        self.record()
        with contextlib.closing(self.fresh()) as guard, patch.object(time,"time",return_value=self.base.EXPIRES):
            with self.assertRaisesRegex(self.base.BudgetExhausted,"expired"): guard.reserve("late",self.base.MODEL,0,1,"")

    def test_active_proof_tampering_fails_closed(self):
        self.record()
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            db.execute("update "+cr.TABLE+" set evidence='tampered'")
            db.commit()
        with self.assertRaisesRegex(cr.ReconciliationError,"adjustment evidence"):
            self.fresh()


if __name__=="__main__":
    unittest.main()
