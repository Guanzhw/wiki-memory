"""Opt in to using the verified early Luna carry-forward correction on a fresh wave."""
import argparse
from collections import defaultdict, deque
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
import cache_r04 as second

require = first.require
NEXT_SHA = "e8f89b95800fad7c129d93a8303319fc7794d33a19b370f584d68c894bc1ac1f"
SOURCE = Path("/workspace/memory-luna-comparison")
PIN = "cce91c08fea4a4f9b3919b158fa4fdc1c87514cf873c2a2e2048d0232ddd0b38"
AUDIT = "wiki_prior_luna_audit"
MEMBERS = "wiki_prior_luna_members"
FIELDS = ("responses","input_tokens","read_tokens","write_30m_tokens","write_12h_tokens","ordinary_tokens",
          "output_tokens","original_nanos","revised_nanos","reduction_nanos")
SOURCES = {
    "launch.py":"7cba99f909380a6051e08c77129043997ee6894eeef5c545b17b8ff79e2a65d1",
    "batch.py":"b99016c481f1a1562b8792a097602307bbd5f4f14d28e5d2dc03d1e858e52de2",
    "factory_reference.py":"867bd24729cc971f53ffe5a804b964474a2ccda6cb763f0161f99b300dae7aad",
    "subscription.py":"d8c2fa024960d2866584a721b23912aadb3f593e470a09eac34f52a2c159e3ac",
    "reference_mount.py":"ec7f931bc50b783007bb8a9b1fc12be2b499b0428af5d2491fb80c8dc0b48107",
    "formal-v2/run.sqlite":"482d0fe4ebab54b9521d850e48ac05844abc6ba0211465707100210667d5beda"}


@dataclass(frozen=True)
class History:
    db: Path
    carry_db: Path
    peers: tuple
    manifest: str
    pin: str
    totals: tuple


HISTORY = History(SOURCE/"formal-v2/run.sqlite",Path("/workspace/wiki-eval-timing/usage.sqlite3"),
                  tuple(Path(f"/workspace/memory-{name}-comparison/formal-v2/run.sqlite") for name in ("terra","sol")),
                  "65dd44331f54cc93307b222a566a150d4a2ea5cdc891330245c979e7c76941f0",PIN,
                  (756,4914116,3659941,1132178,0,121997,146465,687497000,263553860,423943140))


def check_files():
    pins={Path(first.__file__):second.BASE_SCRIPT_SHA,Path(second.__file__):NEXT_SHA}
    pins.update({SOURCE/name:value for name,value in SOURCES.items()})
    require(all(hashlib.sha256(p.read_bytes()).hexdigest()==value for p,value in pins.items()),
            "original source database, frozen host, or preceding guard changed")


def old_rows(history):
    with first.database(history.db) as d:
        d.execute("begin")
        head=d.execute("select value from steps where id='manifest'").fetchone()
        require(head and json.loads(head[0])==history.manifest,"prior protocol fingerprint differs")
        wire=d.execute("select stage,invocation,event,at,detail from wire order by rowid").fetchall()
        source=d.execute("""select steps.id,json_extract(u.value,'$.actual'),json_extract(u.value,'$.time'),
                         json_extract(u.value,'$.usage') from steps,json_each(steps.value,'$.usage') u
                         where json_extract(u.value,'$.event')='model' order by steps.id,u.key""").fetchall()
    require(len(wire)==2*history.totals[0] and len(source)==history.totals[0],"missing or extra prior provider events")
    hooks=defaultdict(deque)
    for stage,model,t,usage in source:
        hooks[stage].append((model,t,json.loads(usage)))
    rows=[]
    for pos in range(0,len(wire),2):
        sent,bill=wire[pos:pos+2]
        stage,inv,_,started,_=sent
        require(sent[2]=="dispatch" and bill[2]=="billing" and sent[:2]==bill[:2] and hooks[stage],
                "unexpected or ambiguous prior dispatch pair")
        model,t,u=hooks[stage].popleft()
        b=json.loads(bill[4])
        require(model==b["actual_model"]=="gpt-6-luna" and started<=bill[3]<=t and
                (pos+2==len(wire) or t<wire[pos+2][3]),"usage hook not inside its unique physical request interval")
        inp,out=u["input_tokens"],u["output_tokens"]
        detail=u["input_tokens_details"]
        hit,write=detail["cached_tokens"],detail["cache_write_tokens"]
        life=detail["cache_write_tokens_details"]
        short,long=life["ttl_30m_tokens"],life["ttl_12h_tokens"]
        require(all(type(n) is int and n>=0 for n in (inp,out,hit,write,short,long)) and
                inp==b["input_tokens"] and out==b["output_tokens"] and inp+out==u["total_tokens"] and
                inp<=272000 and out<=128000 and short+long==write and hit+write<=inp and
                isinstance(b["response_id"],str) and b["response_id"],"token categories or billing receipt disagree")
        previous=125*inp+500*out
        require(previous==b["upper_nanodollars"] and b["nanodollars"]+json.loads(sent[4])["nanodollars"]==previous,
                "old charge or reserve did not reconcile")
        new=10*hit+125*short+250*long+100*(inp-hit-write)+500*out
        rows.append((b["response_id"],"luna",stage,inv,inp,hit,short,long,out,previous,new))
    require(not any(hooks.values()), "orphan provider usage hook")
    rows.sort()
    require(first.digest(rows)==history.pin,"historical Luna cohort SHA256 differs")
    return rows


def inspect(db,orig,snd,history):
    older,charged=second.inspect(db,orig,snd)
    require(second.state(db,older,charged)=="active","both predecessor adjustments must be active")
    rows=old_rows(history)
    ids={r[0] for r in rows}
    require(len(ids)==len(rows),"duplicate provider ID in prior Luna")
    with first.database(history.carry_db) as prior:
        carried=prior.execute("select records,upper_nanos from old_studies where name='luna'").fetchone()
        count,upper=history.totals[0],history.totals[-3]
        require(carried==(count,upper) and prior.execute("""select count(*) from wire where event='carry_forward'
                and json_extract(detail,'$.nanodollars')=?""",(upper,)).fetchone()==(1,),
                "original shared balance lacks the unique complete Luna carry-forward")
        siblings={r[0] for r in prior.execute("select json_extract(detail,'$.response_id') from wire where event='billing'")}
    for peer in history.peers:
        with first.database(peer) as other:
            siblings.update(r[0] for r in other.execute("select json_extract(detail,'$.response_id') from wire where event='billing'"))
    require(ids.isdisjoint(siblings) and ids.isdisjoint(r[0] for r in db.execute(
            "select response_id from sends where response_id is not null")),"provider response counted in another cohort")
    summed=[sum(r[i] for r in rows) for i in range(4,11)]
    inp,hits,short,long,out,old,new=summed
    totals=(len(rows),inp,hits,short,long,inp-hits-short-long,out,old,new,old-new)
    require(totals==history.totals and old>new,"token coverage or conservative reduction differs")
    return dict(zip(FIELDS,totals),cohort_sha256=history.pin,original_manifest=history.manifest,
                requires_pins=[orig.pin,snd.pin],preceding_reductions_nanos=older["original_reduction_nanos"]+older["reduction_nanos"],
                rate_nanos_per_token={"ordinary":100,"cache_read":10,"write_30m":125,"write_12h":250,"output":500}),sorted(ids)


def state(db,summary,ids):
    exists={r[0] for r in db.execute("select name from sqlite_master where type='table' and name in (?,?)",(AUDIT,MEMBERS))}
    if not exists:
        return "unapplied"
    require(exists=={AUDIT,MEMBERS} and [r[0] for r in db.execute(f"select response_id from {MEMBERS} order by response_id")]==ids,
            "historical Luna membership registry differs")
    ev=db.execute(f"select action,evidence,created from {AUDIT} order by seq").fetchall()
    require([r[0] for r in ev] in (["apply"],["apply","revoke"]) and
            all(e==json.dumps(summary,sort_keys=True) and t>0 for _,e,t in ev),"historical Luna audit event differs")
    return "active" if len(ev)==1 else "revoked"


def verify(path=first.DB,orig=first.PROOF,snd=second.PROOF,history=HISTORY):
    with first.database(path) as db:
        db.execute("begin")
        report,ids=inspect(db,orig,snd,history)
        available=first.guard_module().LIMIT-first.totals_now(db,orig.history[0])+report["preceding_reductions_nanos"]
        return dict(report,state=state(db,report,ids),previous_guard_free_nanos=available,
                    combined_guard_free_if_active_nanos=available+report["reduction_nanos"])


def lease(path,shared):
    fd=path.with_name(path.name+".priorluna.lock").open("a")
    try:
        fcntl.flock(fd,(fcntl.LOCK_SH if shared else fcntl.LOCK_EX)|fcntl.LOCK_NB)
    except BaseException:
        fd.close()
        raise
    return fd


def record(action,path,orig,snd,history,base):
    with first.lease(path,True),second.lease(path,True),lease(path,False),first.database(path,True) as db:
        db.execute("begin immediate")
        report,ids=inspect(db,orig,snd,history)
        require((action,state(db,report,ids)) in (("apply","unapplied"),("revoke","active")),"duplicate or unordered adjustment")
        if action=="apply":
            db.execute(f"create table {AUDIT}(seq integer primary key,action text unique not null,evidence text not null,created real not null)")
            db.execute(f"create table {MEMBERS}(response_id text primary key)")
            db.executemany(f"insert into {MEMBERS} values(?)",[(i,) for i in ids])
        else:
            require(first.totals_now(db,orig.history[0])-report["preceding_reductions_nanos"]<=base.LIMIT,
                    "historical Luna adjustment already encumbered")
        db.execute(f"insert into {AUDIT}(action,evidence,created) values(?,?,?)",(action,json.dumps(report,sort_keys=True),time.time()))
        db.commit()
        return dict(report,state="active" if action=="apply" else "revoked")


def combined_class(base,path=first.DB,orig=first.PROOF,snd=second.PROOF,history=HISTORY,**kwargs):
    previous=second.combined_class(base,path,orig,snd,**kwargs)
    class Budget(previous):
        def __init__(self):
            self._prior_luna=None
            try:
                super().__init__()
                self._prior_luna=lease(path,True)
                info=verify(path,orig,snd,history)
                require(info["state"]=="active","historical Luna adjustment is not active")
                self.luna_adjustment=info["reduction_nanos"]
                self.historical-=self.luna_adjustment
            except BaseException:
                self.close()
                raise

        def close(self):
            if getattr(self,"_prior_luna",None):
                self._prior_luna.close()
                self._prior_luna=None
            super().close()

        def status(self):
            out=super().status()
            out["historical_upper_nanos"]+=self.luna_adjustment
            out["prior_luna_repricing_reduction_nanos"]=self.luna_adjustment
            return out
    return Budget


def cli(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="action",required=True)
    sub.add_parser("verify")
    for action in ("apply","revoke"):
        sub.add_parser(action).add_argument("--expect-cohort",required=True)
    sub.add_parser("wave").add_argument("arguments",nargs=argparse.REMAINDER)
    args=parser.parse_args(argv)
    check_files()
    base=first.guard_module()
    first.legacy_check(base)
    if args.action=="verify":
        print(json.dumps(verify(),sort_keys=True))
    elif args.action in ("apply","revoke"):
        require(args.expect_cohort==PIN,"explicit prior Luna cohort pin needed")
        print(json.dumps(record(args.action,first.DB,first.PROOF,second.PROOF,HISTORY,base),sort_keys=True))
    else:
        require(args.arguments[:1]==["run"],"expected wave run")
        require(verify()["state"]=="active","historical Luna adjustment is not active")
        replacement=types.ModuleType("budget")
        replacement.__dict__.update(vars(base))
        replacement.Budget=combined_class(base)
        sys.modules["budget"]=replacement
        first.install_forward_check()
        runner=first.ROOT/"run_wave.py"
        argsv=[str(runner),*args.arguments]
        for f in (first.__file__,second.__file__,__file__):
            argsv.extend(["--dependency",str(Path(f).resolve())])
        sys.argv=argsv
        runpy.run_path(str(runner),run_name="__main__")


if __name__=="__main__":
    try:
        cli()
    except (ValueError,OSError,sqlite3.Error) as exc:
        raise SystemExit(str(exc))
