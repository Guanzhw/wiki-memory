import contextlib
import multiprocessing as mp
from pathlib import Path
import sqlite3
import tempfile
import unittest

import budget


def worker(args):
    ledger,old,ident,started,release,reply=args
    b=budget.Budget(ledger,old)
    started.wait()
    try:
        b.reserve(ident,budget.MODEL,8)
        reply.put("reserved")
        release.wait()
        b.settle(ident,"resp_"+ident,budget.MODEL,8,3)
    except budget.CapacityBusy:
        reply.put("busy")
    finally: b.close()


def orphan(ledger,old):
    b=budget.Budget(ledger,old)
    b.reserve("orphan",budget.MODEL,1)
    import os
    os._exit(0)


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.old=Path(self.tmp.name)/"old.sqlite3"
        self.fast=Path(self.tmp.name)/"fast.sqlite3"
        self.initial=budget.LIMIT-130_000_000
        with contextlib.closing(sqlite3.connect(self.old)) as db, db:
            db.execute("create table wire(stage,invocation,event,t,detail)")
            db.execute("insert into wire values('prior','x','carry_forward',1,json_object('nanodollars',?))",(self.initial,))
        self.b=budget.Budget(self.fast,self.old)
        self.addCleanup(self.b.close)

    def test_process_concurrency_does_not_overreserve_and_busy_can_retry(self):
        count=6
        started=mp.Barrier(count)
        release=mp.Event()
        replies=mp.Queue()
        workers=[mp.Process(target=worker,args=((self.fast,self.old,str(i),started,release,replies),)) for i in range(count)]
        for w in workers:w.start()
        try:
            decisions=[replies.get(timeout=10) for _ in workers]
            self.assertEqual(decisions.count("reserved"),2)
            self.assertEqual(decisions.count("busy"),4)
            self.assertEqual(self.b.status()["held_nanos"],128_002_000)
        finally:
            release.set()
            for w in workers: w.join(5)
        self.assertEqual(self.b.status()["settled_upper_nanos"],5000)
        self.b.reserve("later",budget.MODEL,8)
        self.b.fail("later","local cancellation before network",definitely_unsent=True)
        self.assertEqual(self.b.status()["held_nanos"],0)

    def test_unknown_hold_latches_and_no_duplicate_or_hidden_model(self):
        self.b.reserve("x",budget.MODEL,5)
        self.assertRaises(budget.BudgetFrozen,self.b.reserve,"x",budget.MODEL,5)
        self.assertRaises(ValueError,self.b.reserve,"y","other",5)
        self.b.fail("x","network result unknown")
        self.assertEqual(self.b.status()["held_nanos"],budget.upper(5,128000))
        self.assertRaises(budget.BudgetFrozen,self.b.reserve,"y",budget.MODEL,5)

    def test_crashed_sender_holds_block(self):
        proc=mp.Process(target=orphan,args=(self.fast,self.old))
        proc.start(); proc.join(5)
        self.assertEqual(proc.exitcode,0)
        self.assertRaises(budget.BudgetFrozen,self.b.reserve,"second",budget.MODEL,1)
        self.assertGreater(self.b.status()["held_nanos"],0)

    def test_rejects_insufficient_coverage_and_bad_receipts(self):
        self.assertRaises(budget.BudgetExhausted,self.b.reserve,"large",budget.MODEL,1_000_000)
        self.b.reserve("x",budget.MODEL,9)
        self.assertRaises(budget.BudgetFrozen,self.b.settle,"x","r",budget.MODEL,10,2)
        self.assertEqual(self.b.status()["counts"],{"unknown":1})

    def test_credit_effect_of_settlement_is_persisted_and_receipts_unique(self):
        self.b.reserve("a",budget.MODEL,100)
        self.b.settle("a","r",budget.MODEL,100,50,70)
        self.assertEqual(self.b.status()["settled_upper_nanos"],37500)
        other=budget.Budget(self.fast,self.old)
        self.addCleanup(other.close)
        self.assertEqual(other.status(),self.b.status())
        other.reserve("b",budget.MODEL,100)
        self.assertRaises(budget.BudgetFrozen,other.settle,"b","r",budget.MODEL,100,20)

    def test_historical_upper_bound_on_real_source_without_creating_live_ledger(self):
        inst=object.__new__(budget.Budget)
        inst.old=budget.DEFAULT_OLD_LEDGER
        n,p=inst._historical(budget.CALIBRATION,True)
        self.assertEqual(n,11_134_568_325)
        self.assertIn(budget.CALIBRATION_SHA256,p)

if __name__=="__main__":unittest.main()
