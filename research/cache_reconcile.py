"""Optional retrospective reconciliation of one pinned cohort of settled Responses."""
import argparse
import contextlib
from dataclasses import dataclass
import fcntl
import hashlib
import importlib.util
import json
from pathlib import Path
import runpy
import sqlite3
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
FAST = Path("/workspace/wiki-eval-fast")
RUNS = Path("/workspace/wiki-auto-research/runs")
DB = FAST / "budget.sqlite3"
ORIGINAL = FAST / "budget.py"
GUARD_SHA = "ff49b2a250b262c03e1ec4b8adc56c805f2f54e32f5954c7a4e90ea2b5797b14"
RELAY_SHA = "d1c361d2be15660c3d0489b22b553cd5b1526d5de724733953ce9cbad2adc6a3"
PIN = "787d5cad166679b4e346c863937707b5f957b1d7cbdc4a1fe72a910a5f55c8ba"
OLD_PROOF = '["/workspace/wiki-eval-timing/usage.sqlite3",1252,1252,"adeb35fadbc190c109751e9f825af4639c1ec886153c162df0b8ac172945bceb"]'
METHOD = "gpt-6-luna/default,short:cache-read=10,other-input<=250,output=500:nanoUSD/token/v1"
TABLE = "wiki_cache917_audit"
COLUMNS = "id,response_id,model,actual_input,cached_input,actual_output,cost_nanos,request_hash"
METRICS = ("responses", "input_tokens", "cached_input_tokens", "output_tokens",
           "original_nanos", "revised_nanos", "reduction_nanos")
GUARD = None


class ReconciliationError(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise ReconciliationError(reason)


def digest(value):
    return hashlib.sha256(json.dumps(value, separators=(",", ":"), sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class Evidence:
    cutoff: float
    pin: str
    totals: tuple
    sources: tuple
    history: tuple


PROOF = Evidence(
    1795884625.0627038, PIN,
    (917, 7079229, 5595406, 251885, 1010846125, 552852310, 457993815),
    ((DB, 366),) + tuple((RUNS/"001-source-wiki"/n/"receipts.sqlite3", k) for n,k in
        (("dev-candidate",131),("confirmation-baseline",259),("confirmation-candidate",129))) +
    tuple((RUNS/"002-matched-feedback/probe"/n/"receipts.sqlite3", k) for n,k in
        (("read-1-v1",8),("read-1-v2",6),("read-2-v1",6),("read-2-v2",6),("write-v1",0),("write-v2",6))),
    (11134568325, OLD_PROOF))


def guard_module():
    global GUARD
    if GUARD is None:
        require(hashlib.sha256(ORIGINAL.read_bytes()).hexdigest() == GUARD_SHA, "original guard changed")
        require(hashlib.sha256((FAST/"governed_proxy.py").read_bytes()).hexdigest() == RELAY_SHA,
                "original default-tier receipt verifier changed")
        spec = importlib.util.spec_from_file_location("wiki_cache_original_budget", ORIGINAL)
        GUARD = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(GUARD)
    return GUARD


@contextlib.contextmanager
def database(path, writable=False):
    mode = "rw" if writable else "ro"
    conn = sqlite3.connect(path.resolve().as_uri()+"?mode="+mode, uri=True, isolation_level=None, timeout=30)
    try:
        if not writable:
            conn.execute("pragma query_only=on")
        yield conn
    finally:
        conn.close()


def legacy_check(base):
    # This is the read-only part of the frozen constructor. The full constructor
    # performs schema initialization and must not be used by the verify command.
    view = object.__new__(base.Budget)
    view.old = base.DEFAULT_OLD_LEDGER
    require(view._historical(base.CALIBRATION, True) == PROOF.history, "legacy evidence changed")


def aggregate(rows):
    incoming = hits = outgoing = previous = revised = 0
    for call, response, model, inp, cached, out, cost, req_hash in rows:
        require(call and response and model == "gpt-6-luna" and isinstance(req_hash, str) and len(req_hash) == 64,
                "invalid cohort identity")
        require(all(type(n) is int for n in (inp,cached,out,cost)) and
                0 <= cached <= inp <= 272000 and 0 <= out <= 128000 and cost == 125*inp + 500*out,
                "unsupported token profile or original price")
        incoming += inp
        hits += cached
        outgoing += out
        previous += cost
        revised += 10*cached + 250*(inp-cached) + 500*out
    return (len(rows), incoming, hits, outgoing, previous, revised, previous-revised)


def inspect(conn, proof):
    history = conn.execute("select upper_nanos,proof from history where id=1").fetchone()
    require(history == proof.history, "base historical balance or evidence changed")
    rows = conn.execute(f"select {COLUMNS} from sends where status='settled' and ended<=? order by id",
                        (proof.cutoff,)).fetchall()
    require(digest(rows) == proof.pin, "settled receipt cohort SHA256 differs")
    by_call = {r[0]:r for r in rows}
    require(len(by_call) == len(rows) == len({r[1] for r in rows}), "duplicate physical or provider ID")
    totals = aggregate(rows)
    require(totals == proof.totals and totals[-1] > 0, "repricing or totals differ")
    matched = set()
    # Compare both ledgers for every receipt. Source files can grow after the cohort.
    # Never load prompts, responses, request headers, or another benchmark's contents.
    sql = ("select call_id,response_id,actual_model,input_tokens,cached_tokens,output_tokens,"
           "upper_nanodollars,sha,upstream_request_id from proxy_calls where status='settled'")
    for path, expected in proof.sources:
        count = 0
        with database(path) as source:
            for *fields, upstream in source.execute(sql):
                ident=fields[0]
                if ident not in by_call:
                    continue
                require(ident not in matched and upstream and tuple(fields)==by_call[ident],
                        "duplicate, missing, or conflicting transport evidence")
                matched.add(ident)
                count += 1
        require(count == expected, "source coverage differs")
    require(len(matched) == len(rows), "some settled receipts have no transport evidence")
    return dict(zip(METRICS, totals), cohort_sha256=proof.pin, method=METHOD)


def state(conn, summary):
    if not conn.execute("select 1 from sqlite_master where type='table' and name=?", (TABLE,)).fetchone():
        return "unapplied"
    events = conn.execute(f"select action,evidence,guard_sha,recorded_at from {TABLE} order by seq").fetchall()
    require([r[0] for r in events] in (["apply"],["apply","revoke"]), "invalid audit event chain")
    for _, evidence, guard_sha, recorded_at in events:
        require(evidence==json.dumps(summary,sort_keys=True) and guard_sha==GUARD_SHA and recorded_at>0,
                "invalid recorded adjustment evidence")
    return "active" if len(events)==1 else "revoked"


def totals_now(conn, baseline):
    return conn.execute("""select ?+coalesce(sum(case when status='settled' then cost_nanos
                           when status in ('reserved','unknown') then held_nanos else 0 end),0) from sends""",
                        (baseline,)).fetchone()[0]


def verify(path=DB, proof=PROOF):
    with database(path) as conn:
        conn.execute("begin")
        summary=inspect(conn,proof)
        return dict(summary, state=state(conn,summary), original_upper_with_holds_nanos=totals_now(conn,proof.history[0]))


def lease(path, shared):
    handle=path.with_name(path.name+".cache917.lock").open("a")
    try:
        fcntl.flock(handle, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX)|fcntl.LOCK_NB)
    except BaseException:
        handle.close()
        raise
    return handle


def record(action, path, proof, base):
    # Exclusive only against versions of the guard that understand this adjustment.
    # Legacy guards share the sends ledger, always use the higher upper bound and
    # synchronize dispatch through the same SQLite BEGIN IMMEDIATE transaction.
    with lease(path,False), database(path,True) as conn:
        conn.execute("begin immediate")
        summary=inspect(conn,proof)
        current=state(conn,summary)
        require((action,current) in (("apply","unapplied"),("revoke","active")),
                "action already recorded or out of order")
        raw=totals_now(conn,proof.history[0])
        if action=="revoke":
            require(raw <= base.LIMIT, "reduction has been encumbered; rollback would cease covering existing charges")
        conn.execute(f"""create table if not exists {TABLE}(
            seq integer primary key, action text unique not null check(action in ('apply','revoke')),
            evidence text not null, guard_sha text not null, recorded_at real not null)""")
        conn.execute(f"insert into {TABLE}(action,evidence,guard_sha,recorded_at) values(?,?,?,?)",
                     (action,json.dumps(summary,sort_keys=True),GUARD_SHA,time.time()))
        conn.commit()
    return dict(summary,state="active" if action=="apply" else "revoked")


def calibrated_class(base, path=DB, proof=PROOF, **init_args):
    class CalibratedBudget(base.Budget):
        def __init__(self):
            self._adjustment_lease=lease(path,True)
            try:
                super().__init__(path=path, **init_args)
                report=verify(path,proof)
                require(report["state"]=="active", "verified adjustment is not active")
                self.reduction=report["reduction_nanos"]
                # The original guard has a single numeric historical term. Its raw
                # database header and every settle/reserve record remain unchanged.
                self.historical-=self.reduction
            except BaseException:
                self.close()
                raise

        def close(self):
            if hasattr(self,"_hold"):
                super().close()
            if getattr(self,"_adjustment_lease",None):
                self._adjustment_lease.close()
                self._adjustment_lease=None

        def status(self):
            report=super().status()
            report["historical_upper_nanos"]+=self.reduction
            report["settled_repricing_reduction_nanos"]=self.reduction
            return report
    return CalibratedBudget


def check_forward_price(prepared):
    # A 12-hour override at an explicit input breakpoint exceeds the frozen original
    # guard's default cache-write rate. Read only protocol options, never text or
    # function argument strings (which can mention any TTL without selecting it).
    def check(node, key):
        if isinstance(node,dict) and key in node:
            options=node[key]
            require(isinstance(options,dict) and options.get("ttl","30m")=="30m",
                    "selected cache-write price exceeds the original forward guard")

    check(prepared,"prompt_cache_options")
    inputs=prepared.get("input",[])
    if isinstance(inputs,list):
        for item in inputs:
            check(item,"prompt_cache_breakpoint")
            if isinstance(item,dict) and isinstance(item.get("content"),list):
                for part in item["content"]:
                    check(part,"prompt_cache_breakpoint")


def install_forward_check():
    # Frozen study imports OpenAI from this module in execute(); Relay calls count()
    # for the exact same prepared body before the budget reserve and inference.
    sys.path.insert(0,str(FAST))
    import governed_proxy
    require(Path(governed_proxy.__file__).resolve()==FAST/"governed_proxy.py","wrong relay module")
    original=governed_proxy.OpenAI
    class OriginalRatesOnly(original):
        def count(self,prepared):
            check_forward_price(prepared)
            return super().count(prepared)
    governed_proxy.OpenAI=OriginalRatesOnly


def cli(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="action",required=True)
    sub.add_parser("verify")
    for action in ("apply","revoke"):
        sub.add_parser(action).add_argument("--expect-cohort",required=True)
    wave=sub.add_parser("wave")
    wave.add_argument("wave_args",nargs=argparse.REMAINDER)
    args=parser.parse_args(argv)
    base=guard_module()
    legacy_check(base)
    if args.action=="verify":
        print(json.dumps(verify(),sort_keys=True))
    elif args.action in ("apply","revoke"):
        require(args.expect_cohort==PIN,"explicit pinned cohort confirmation required")
        print(json.dumps(record(args.action,DB,PROOF,base),sort_keys=True))
    else:
        require(args.wave_args[:1]==["run"],"wave accepts run arguments only")
        require(verify()["state"]=="active","adjustment is not active")
        # Only the parent hosting the governed relay instantiates Budget. No global
        # installation, child configuration, proxy routing or old source file changes.
        import types
        replacement=types.ModuleType("budget")
        replacement.__dict__.update(vars(base))
        replacement.Budget=calibrated_class(base)
        sys.modules["budget"]=replacement
        install_forward_check()
        runner=ROOT/"run_wave.py"
        sys.argv=[str(runner),*args.wave_args,"--dependency",str(Path(__file__).resolve())]
        runpy.run_path(str(runner),run_name="__main__")


if __name__=="__main__":
    try:
        cli()
    except (ValueError,OSError,sqlite3.Error) as exc:
        raise SystemExit(str(exc))
