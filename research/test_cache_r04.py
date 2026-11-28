import contextlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

import cache_r04 as ext
import cache_reconcile as first
import test_cache_reconcile as original_tests


class TwoCohorts(unittest.TestCase):
    def setUp(self):
        original_tests.ReconciliationTest.setUp(self)
        self.first=self.proof
        first.record("apply",self.path,self.first,self.base)
        self.wave=self.path.parent/"wave"
        self.wave.mkdir()
        (self.wave/"freeze.json").write_text(json.dumps({"transport":"original-prepaid-api","model":self.base.MODEL,
             "files":{str(first.ORIGINAL):first.GUARD_SHA,str(first.FAST/"governed_proxy.py"):first.RELAY_SHA}}))
        self.wave_db=self.wave/"receipts.sqlite3"
        with contextlib.closing(sqlite3.connect(self.wave_db)) as s:
            s.execute("""create table proxy_calls(call_id,response_id,actual_model,input_tokens,cached_tokens,
                      output_tokens,upper_nanodollars,sha,upstream_request_id,status)""")
            self.raw.reserve("c2",self.base.MODEL,1000,100,"a"*64)
            val=self.raw.settle("c2","resp2",self.base.MODEL,1000,5,990)
            s.execute("insert into proxy_calls values(?,?,?,?,?,?,?,?,?,?)",
                      ("c2","resp2",self.base.MODEL,1000,990,5,val,"a"*64,"up2","settled"))
            s.commit()
        with first.database(self.path) as db:
            self.rows=db.execute("select "+first.COLUMNS+" from sends where id='c2'").fetchall()
            self.hi=db.execute("select ended from sends where id='c2'").fetchone()[0]
        self.second=ext.Proof(self.hi,first.digest(self.rows),first.aggregate(self.rows),((self.wave,1),))
        self.raw_before=original_tests.ReconciliationTest.original_rows(self)

    def view(self):
        return ext.verify(self.path,self.first,self.second)

    def update(self,action):
        return ext.record(action,self.path,self.first,self.second,self.base)

    def combined(self):
        return ext.combined_class(self.base,self.path,self.first,self.second,old_ledger=self.old)()

    def single(self):
        return first.calibrated_class(self.base,self.path,self.first,old_ledger=self.old)()

    def test_audit_and_registration_keep_earlier_rows_unchanged(self):
        info=self.view()
        self.assertEqual(info["state"],"unapplied")
        self.assertEqual(info["reduction_nanos"],112600)
        self.assertEqual(info["combined_guard_free_if_active_nanos"]-info["first_guard_free_nanos"],112600)
        self.assertFalse(self.path.with_name(self.path.name+".r04-reconciliation.lock").exists())
        self.update("apply")
        with first.database(self.path) as db:
            self.assertEqual(db.execute("select id,response_id from "+ext.MEMBERS).fetchall(),[("c2","resp2")])
            self.assertEqual(db.execute("select action from "+first.TABLE).fetchall(),[("apply",)])
        self.assertEqual(original_tests.ReconciliationTest.original_rows(self),self.raw_before)

    def test_stacked_guard_only_adds_the_marginal_credit(self):
        self.update("apply")
        with contextlib.closing(self.combined()) as two, contextlib.closing(self.single()) as one:
            s=two.status()
            self.assertEqual(s["free_nanos"]-one.status()["free_nanos"],112600)
            self.assertEqual(s["free_nanos"]-self.raw.status()["free_nanos"],156200+112600)
            self.assertEqual(s["historical_upper_nanos"],self.raw.historical)
            self.assertEqual(s["settled_repricing_reduction_nanos"],156200)
            self.assertEqual(s["r04_repricing_reduction_nanos"],112600)
            orig=two.reserve("after",self.base.MODEL,1000,128000,"d"*64)
            self.assertEqual(orig,self.base.upper(1000,128000))
            self.assertEqual(one.status()["held_nanos"],orig)
            self.assertEqual(two.settle("after","resp3",self.base.MODEL,1000,5,990),self.base.upper(1000,5))
            two.reserve("lost",self.base.MODEL,1000,128000,"f"*64)
            two.fail("lost","unknown returned status")
            for guard in (one,two):
                self.assertEqual(guard.status()["held_nanos"],orig)
                with self.assertRaises(self.base.BudgetFrozen): guard.reserve("never",self.base.MODEL,1,1,"")
        self.assertEqual(self.view()["responses"],1)

    def test_duplicate_apply_cannot_compound(self):
        def attempt(_):
            try: return self.update("apply")["state"]
            except (BlockingIOError,ValueError): return "rejected"
        with ThreadPoolExecutor(2) as workers:
            self.assertCountEqual(workers.map(attempt,range(2)),["active","rejected"])
        with self.assertRaisesRegex(ValueError,"already"): self.update("apply")

    def test_unknown_within_frozen_interval_and_source_disagreement_abort(self):
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            db.execute("update sends set status='unknown' where id='c2'")
            db.commit()
        with self.assertRaisesRegex(ValueError,"unresolved"): self.update("apply")
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            db.execute("update sends set status='settled' where id='c2'")
            db.commit()
        with contextlib.closing(sqlite3.connect(self.wave_db)) as db:
            db.execute("update proxy_calls set sha='other'")
            db.commit()
        with self.assertRaisesRegex(ValueError,"unmatched"): self.update("apply")
        with first.database(self.path) as db:
            self.assertFalse(db.execute("select name from sqlite_master where name=?",(ext.AUDIT,)).fetchall())

    def test_overlap_and_duplicate_source_rejected(self):
        for second in (replace(self.second,pin=self.first.pin),replace(self.second,through=self.first.cutoff)):
            with self.assertRaisesRegex(ValueError,"overlapping"):
                ext.verify(self.path,self.first,second)
        with self.assertRaisesRegex(ValueError,"duplicate"):
            ext.verify(self.path,self.first,replace(self.second,waves=self.second.waves*2))

    def test_revoke_preserves_first_adjustment_and_registrations(self):
        with contextlib.closing(self.single()):
            self.update("apply")
        with contextlib.closing(self.combined()):
            with self.assertRaises(BlockingIOError): self.update("revoke")
            with self.assertRaises(BlockingIOError): first.record("revoke",self.path,self.first,self.base)
        self.assertEqual(self.update("revoke")["state"],"revoked")
        self.assertEqual(first.verify(self.path,self.first)["state"],"active")
        with self.assertRaises(ValueError): self.combined()
        with self.assertRaises(ValueError): self.update("apply")

    def test_revoke_refused_if_second_credit_used(self):
        self.update("apply")
        with contextlib.closing(self.combined()) as both:
            raw=self.base.LIMIT-self.raw.status()["free_nanos"]-156200
            with patch.object(self.base,"LIMIT",raw+1):
                both.reserve("more",self.base.MODEL,500,10,"e"*64)
                both.settle("more","rr",self.base.MODEL,500,10,450)
        with patch.object(self.base,"LIMIT",raw+1), self.assertRaisesRegex(ValueError,"encumbered"):
            self.update("revoke")

    def test_revoking_first_prevents_second_use_even_after_application(self):
        self.update("apply")
        first.record("revoke",self.path,self.first,self.base)
        with self.assertRaisesRegex(ValueError,"active"): self.combined()

    def test_changed_wave_provenance_and_registry_disallow_use(self):
        self.update("apply")
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            db.execute("delete from "+ext.MEMBERS)
            db.commit()
        with self.assertRaisesRegex(ValueError,"membership"): self.combined()
        f=self.wave/"freeze.json"
        cfg=json.loads(f.read_bytes())
        cfg["transport"]="offline-fixture"
        f.write_text(json.dumps(cfg))
        with self.assertRaisesRegex(ValueError,"route"): self.view()


if __name__=="__main__":
    unittest.main()
