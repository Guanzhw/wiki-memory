from concurrent.futures import ThreadPoolExecutor
import contextlib
from dataclasses import replace
import json
import sqlite3
import unittest
from unittest.mock import patch

import cache_luna_prior as early
import cache_reconcile as first
import cache_r04 as second
import test_cache_r04 as setup


class PriorLuna(unittest.TestCase):
    def setUp(self):
        setup.TwoCohorts.setUp(self)
        second.record("apply",self.path,self.first,self.second,self.base)
        self.earlydb=self.path.parent/"prior.sqlite3"
        self.peer=self.path.parent/"other-model.sqlite3"
        self.usage=[]
        stage,inv,model="s","inv","gpt-6-luna"
        rows=[]
        with contextlib.closing(sqlite3.connect(self.earlydb)) as d:
            d.execute("create table steps(id primary key,value text)")
            d.execute("create table wire(stage,invocation,event,at real,detail text)")
            d.execute("insert into steps values(?,?)",("manifest",json.dumps("manifest")))
            for i,(hit,short,long) in enumerate(((800,100,0),(900,50,20))):
                inp,out=1000,5
                prev=inp*125+out*500
                reply=f"early-{i}"
                charge=prev-1000000
                d.execute("insert into wire values(?,?,?,?,?)",(stage,inv,"dispatch",3*i,json.dumps({"nanodollars":1000000})))
                d.execute("insert into wire values(?,?,?,?,?)",(stage,inv,"billing",3*i+1,json.dumps(
                    dict(response_id=reply,actual_model=model,input_tokens=inp,output_tokens=out,upper_nanodollars=prev,nanodollars=charge))))
                new=hit*10+short*125+long*250+(inp-hit-short-long)*100+out*500
                rows.append((reply,"luna",stage,inv,inp,hit,short,long,out,prev,new))
                self.usage.append(dict(event="model",actual=model,time=3*i+1.01,usage=dict(
                    input_tokens=inp,output_tokens=out,total_tokens=inp+out,input_tokens_details=dict(
                        cached_tokens=hit,cache_write_tokens=short+long,cache_write_tokens_details=dict(
                            ttl_30m_tokens=short,ttl_12h_tokens=long)))))
            d.execute("insert into steps values(?,?)",(stage,json.dumps({"usage":self.usage})))
            d.commit()
        old=sum(r[-2] for r in rows)
        new=sum(r[-1] for r in rows)
        # Set up the historical source so its pre-pinned total and old-ledger proof
        # match the synthetic original budget while it contains the known carry.
        with contextlib.closing(sqlite3.connect(self.old)) as d:
            d.execute("update wire set event='carry_forward',detail=? where rowid=1",(json.dumps({"nanodollars":old}),))
            d.execute("update wire set detail=? where rowid=2",(json.dumps({"nanodollars":6000000000-old}),))
            d.execute("create table old_studies(name,records,upper_nanos)")
            d.execute("insert into old_studies values('luna',2,?)",(old,))
            d.commit()
        with contextlib.closing(sqlite3.connect(self.peer)) as d:
            d.execute("create table wire(event,detail)")
            d.execute("insert into wire values('billing',?)",(json.dumps({"response_id":"other"}),))
            d.commit()
        self.history=early.History(self.earlydb,self.old,(self.peer,),"manifest",first.digest(sorted(rows)),
                                   (2,2000,1700,150,20,130,10,old,new,old-new))

    def apply(self,action):
        return early.record(action,self.path,self.first,self.second,self.history,self.base)

    def view(self):
        return early.verify(self.path,self.first,self.second,self.history)

    def guard(self):
        return early.combined_class(self.base,self.path,self.first,self.second,self.history,old_ledger=self.old)()

    def edit_usage(self):
        with contextlib.closing(sqlite3.connect(self.earlydb)) as d:
            d.execute("update steps set value=? where id='s'",(json.dumps({"usage":self.usage}),))
            d.commit()

    def test_duplicate_credit_and_concurrent_applications(self):
        self.assertEqual(self.view()["state"],"unapplied")
        self.assertFalse(self.path.with_name(self.path.name+".priorluna.lock").exists())
        def call(_):
            try: return self.apply("apply")["state"]
            except (BlockingIOError,ValueError): return "rejected"
        with ThreadPoolExecutor(2) as workers:
            self.assertCountEqual(workers.map(call,range(2)),["active","rejected"])
        with self.assertRaises(ValueError): self.apply("apply")
        with first.database(self.path) as db:
            self.assertEqual(db.execute("select count(*) from "+early.MEMBERS).fetchone(),(2,))

    def test_applied_delta_only_and_fresh_receipts_use_full_cost(self):
        self.apply("apply")
        with contextlib.closing(setup.TwoCohorts.combined(self)) as old,contextlib.closing(self.guard()) as cur:
            low=old.status()
            high=cur.status()
            self.assertEqual(high["free_nanos"]-low["free_nanos"],self.history.totals[-1])
            self.assertEqual(high["historical_upper_nanos"],self.raw.historical)
            reserve=cur.reserve("newer",self.base.MODEL,1000,128000,"d"*64)
            self.assertEqual(reserve,self.base.upper(1000,128000))
            self.assertEqual(old.status()["held_nanos"],reserve)
            self.assertEqual(cur.settle("newer","newer-id",self.base.MODEL,1000,2,990),self.base.upper(1000,2))
            cur.reserve("lost",self.base.MODEL,1,128000,"e"*64)
            cur.fail("lost","unknown")
            with self.assertRaises(self.base.BudgetFrozen): cur.reserve("blocked",self.base.MODEL,1,1,"e"*64)
            self.assertEqual(cur.status()["held_nanos"],self.base.upper(1,128000))
        self.assertEqual(self.view()["responses"],2)

    def test_misordered_hook_and_receipt_rejected(self):
        self.usage[0]["time"]=self.usage[1]["time"]
        self.edit_usage()
        with self.assertRaisesRegex(ValueError,"interval"): self.apply("apply")

    def test_inconsistent_provider_token_buckets_rejected(self):
        self.usage[0]["usage"]["input_tokens_details"]["cache_write_tokens"]+=1
        self.edit_usage()
        with self.assertRaisesRegex(ValueError,"token categories"): self.apply("apply")

    def test_prior_fast_and_cross_model_overlap_rejected(self):
        with contextlib.closing(sqlite3.connect(self.peer)) as d:
            d.execute("insert into wire values('billing',?)",(json.dumps({"response_id":"early-0"}),))
            d.commit()
        with self.assertRaisesRegex(ValueError,"another cohort"): self.apply("apply")
        with contextlib.closing(sqlite3.connect(self.peer)) as d:
            d.execute("delete from wire")
            d.commit()
        self.raw.reserve("has",self.base.MODEL,10,100,"e"*64)
        self.raw.settle("has","early-1",self.base.MODEL,10,1,0)
        with self.assertRaisesRegex(ValueError,"another cohort"): self.apply("apply")

    def test_original_carry_and_all_hooks_required(self):
        with first.database(self.old,True) as db:
            db.execute("update old_studies set records=3")
        with self.assertRaisesRegex(ValueError,"carry-forward"): self.apply("apply")
        self.usage.pop()
        self.edit_usage()
        with self.assertRaisesRegex(ValueError,"missing or extra"): self.apply("apply")

    def test_revoke_with_predecessors_and_balances_preserved(self):
        before=self.raw.status()
        self.apply("apply")
        with contextlib.closing(self.guard()):
            with self.assertRaises(BlockingIOError): self.apply("revoke")
            with self.assertRaises(BlockingIOError): second.record("revoke",self.path,self.first,self.second,self.base)
        self.assertEqual(self.apply("revoke")["state"],"revoked")
        with self.assertRaises(ValueError): self.guard()
        self.assertEqual(setup.TwoCohorts.view(self)["state"],"active")
        self.assertEqual(self.raw.status(),before)

    def test_active_spend_refuses_to_remove_its_coverage(self):
        self.apply("apply")
        with contextlib.closing(self.guard()) as cur:
            previous=cur.status()["free_nanos"]-self.history.totals[-1]
            ceiling=self.base.LIMIT-previous+1
            with patch.object(self.base,"LIMIT",ceiling):
                cur.reserve("spend",self.base.MODEL,400,10,"f"*64)
                cur.settle("spend","last",self.base.MODEL,400,4,390)
        with patch.object(self.base,"LIMIT",ceiling),self.assertRaisesRegex(ValueError,"encumbered"):
            self.apply("revoke")


if __name__=="__main__":
    unittest.main()
