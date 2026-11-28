"""Guard an optional second, disjoint reconciliation of completed R01–R04 Luna sends."""
import argparse
from dataclasses import dataclass
import fcntl
import hashlib
import json
from pathlib import Path
import runpy
import sqlite3
import sys
import time
import types

import cache_reconcile as first

BASE_SCRIPT_SHA = "d7486196caba09ee5d88974b8f05e72768541392b3dc6c27a86dd4486676fb7b"
PIN = "98c67b875fc26182d91ca1ff9214ba070426d28d6010796fcd7b6183ff597b77"
AUDIT = "wiki_r04_cache_adjustment"
MEMBERS = "wiki_r04_cache_members"
require = first.require


@dataclass(frozen=True)
class Proof:
    through: float
    pin: str
    totals: tuple
    waves: tuple


SOURCES = (("r01-candidate",71),("r01-original-feedback",44),
           ("r02-candidate",59),("r02-incumbent-feedback",20),("r02-original-feedback",48),
           ("r03-candidate",66),("r03-incumbent-feedback",27),("r03-original-feedback",55),
           ("r04-candidate",66),("r04-incumbent-feedback",22),("r04-original-feedback",53))
PROOF = Proof(1795891230.3873253, PIN, (531,3670014,2812089,133380,525441750,309292140,216149610),
              tuple((first.ROOT/"runs"/name,count) for name,count in SOURCES))


def inspect(db, original, proof):
    base = first.inspect(db, original)
    require(first.state(db,base)=="active", "original pinned reconciliation must already be active")
    require(proof.through>original.cutoff and proof.pin!=original.pin, "overlapping or identical cohort interval")
    # Check the complete interval, including uncertain and unsettled requests, and
    # demand that all positive members are settled and identified in the wave journals.
    other=db.execute("""select count(*) from sends where status!='settled' and
                     ((started>? and started<=?) or (ended>? and ended<=?))""",
                     (original.cutoff, proof.through, original.cutoff, proof.through)).fetchone()[0]
    require(other==0,"new cohort interval has an unresolved or non-settled dispatch")
    rows=db.execute(f"""select {first.COLUMNS} from sends where status='settled' and ended>? and ended<=?
                    order by id""",(original.cutoff,proof.through)).fetchall()
    totals=first.aggregate(rows)
    require(first.digest(rows)==proof.pin and totals==proof.totals and totals[-1]>0,"new pinned cohort differs")
    calls={r[0]:r for r in rows}
    responses={r[1] for r in rows}
    require(len(rows)==len(calls)==len(responses),"duplicate provider or dispatch ID")
    for call,response in db.execute("select id,response_id from sends where status='settled' and ended<=?",
                                    (original.cutoff,)):
        require(call not in calls and response not in responses,"physical response has already been reconciled")
    transport=set()
    for folder,count in proof.waves:
        config=json.loads((folder/"freeze.json").read_bytes())
        require(config["transport"]=="original-prepaid-api" and config["model"]=="gpt-6-luna" and
                config["files"].get(str(first.ORIGINAL))==first.GUARD_SHA and
                config["files"].get(str(first.FAST/"governed_proxy.py"))==first.RELAY_SHA,
                "wave route, model, or original guard evidence differs")
        with first.database(folder/"receipts.sqlite3") as peer:
            receipts=peer.execute("""select call_id,response_id,actual_model,input_tokens,cached_tokens,
                                  output_tokens,upper_nanodollars,sha,upstream_request_id,status
                                  from proxy_calls""").fetchall()
        require(len(receipts)==count, "wave contains a missing or extra physical dispatch")
        for *row,request,status in receipts:
            call=row[0]
            require(status=="settled" and request and call not in transport and tuple(row)==calls.get(call),
                    "wave contains an unknown, duplicate, or unmatched provider response")
            transport.add(call)
    require(transport==calls.keys(), "missing wave transport evidence")
    added=dict(zip(first.METRICS,totals),cohort_sha256=proof.pin,method=first.METHOD,
               requires_original_cohort=original.pin, original_reduction_nanos=base["reduction_nanos"])
    return added, [(r[0],r[1]) for r in rows]


def state(db, summary, members):
    existing={r[0] for r in db.execute("select name from sqlite_master where type='table' and name in (?,?)",
                                      (AUDIT,MEMBERS))}
    if not existing:
        return "unapplied"
    require(existing=={AUDIT,MEMBERS},"incomplete reconciliation tables")
    stored=db.execute(f"select id,response_id from {MEMBERS} order by id").fetchall()
    require(stored==members,"pinned membership differs from registry")
    actions=db.execute(f"select action,evidence,created from {AUDIT} order by seq").fetchall()
    require([a for a,_,_ in actions] in (["apply"],["apply","revoke"]) and
            all(e==json.dumps(summary,sort_keys=True) and t>0 for _,e,t in actions),"invalid second audit chain")
    return "active" if len(actions)==1 else "revoked"


def verify(path=first.DB, original=first.PROOF, proof=PROOF):
    with first.database(path) as db:
        db.execute("begin")
        summary,members=inspect(db,original,proof)
        label=state(db,summary,members)
        raw=first.totals_now(db,original.history[0])
        one=summary["original_reduction_nanos"]
        two=summary["reduction_nanos"]
        limit=first.guard_module().LIMIT
        return dict(summary,state=label,first_guard_free_nanos=limit-raw+one,
                    combined_guard_free_if_active_nanos=limit-raw+one+two)


def lease(path,shared):
    fd=path.with_name(path.name+".r04-reconciliation.lock").open("a")
    try:
        fcntl.flock(fd,(fcntl.LOCK_SH if shared else fcntl.LOCK_EX)|fcntl.LOCK_NB)
    except BaseException:
        fd.close()
        raise
    return fd


def record(action,path,original,proof,base):
    # Shared first lease keeps v1 active across the transaction. Unmodified v1
    # workers can continue with their original funds view if they are already live.
    with first.lease(path,True), lease(path,False), first.database(path,True) as db:
        db.execute("begin immediate")
        summary,members=inspect(db,original,proof)
        previous=state(db,summary,members)
        require((action,previous) in (("apply","unapplied"),("revoke","active")),
                "second reconciliation already recorded or already withdrawn")
        if action=="revoke":
            require(first.totals_now(db,original.history[0])-summary["original_reduction_nanos"]<=base.LIMIT,
                    "second reconciliation already encumbered")
        else:
            db.execute(f"""create table {AUDIT}(seq integer primary key,action text unique not null
                       check(action in ('apply','revoke')),evidence text not null,created real not null)""")
            db.execute(f"create table {MEMBERS}(id text primary key,response_id text unique not null)")
            db.executemany(f"insert into {MEMBERS} values(?,?)",members)
        db.execute(f"insert into {AUDIT}(action,evidence,created) values(?,?,?)",
                   (action,json.dumps(summary,sort_keys=True),time.time()))
        db.commit()
    return dict(summary,state="active" if action=="apply" else "revoked")


def combined_class(base,path=first.DB,original=first.PROOF,proof=PROOF,**init_args):
    pinned=first.calibrated_class(base,path,original,**init_args)
    class CombinedBudget(pinned):
        def __init__(self):
            self._second=None
            try:
                super().__init__()  # validates and deducts the first adjustment once
                self._second=lease(path,True)
                status=verify(path,original,proof)
                require(status["state"]=="active","second reconciliation is not active")
                self.additional=status["reduction_nanos"]
                self.historical-=self.additional
            except BaseException:
                self.close()
                raise

        def status(self):
            out=super().status()
            out["historical_upper_nanos"]+=self.additional
            out["r04_repricing_reduction_nanos"]=self.additional
            return out

        def close(self):
            if getattr(self,"_second",None):
                self._second.close()
                self._second=None
            super().close()
    return CombinedBudget


def cli(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="action",required=True)
    sub.add_parser("verify")
    for action in ("apply","revoke"):
        sub.add_parser(action).add_argument("--expect-cohort",required=True)
    sub.add_parser("wave").add_argument("arguments",nargs=argparse.REMAINDER)
    args=parser.parse_args(argv)
    require(hashlib.sha256(Path(first.__file__).read_bytes()).hexdigest()==BASE_SCRIPT_SHA,"original launcher changed")
    base=first.guard_module()
    first.legacy_check(base)
    if args.action=="verify":
        print(json.dumps(verify(),sort_keys=True))
    elif args.action in ("apply","revoke"):
        require(args.expect_cohort==PIN,"explicit second cohort pin needed")
        print(json.dumps(record(args.action,first.DB,first.PROOF,PROOF,base),sort_keys=True))
    else:
        require(args.arguments[:1]==["run"],"expected wave run")
        require(verify()["state"]=="active","second reconciliation is not active")
        replacement=types.ModuleType("budget")
        replacement.__dict__.update(vars(base))
        replacement.Budget=combined_class(base)
        sys.modules["budget"]=replacement
        first.install_forward_check()
        runner=first.ROOT/"run_wave.py"
        sys.argv=[str(runner),*args.arguments,"--dependency",str(Path(first.__file__).resolve()),
                  "--dependency",str(Path(__file__).resolve())]
        runpy.run_path(str(runner),run_name="__main__")


if __name__=="__main__":
    try:
        cli()
    except (ValueError,OSError,sqlite3.Error) as exc:
        raise SystemExit(str(exc))
