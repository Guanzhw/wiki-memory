"""Run one frozen wiki-memory candidate through the established Codex CLI and prepaid relay."""
import argparse
import contextlib
from collections import Counter
import fcntl
import hashlib
import hmac
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import uuid

HERE = Path(__file__).resolve().parent
FAST = HERE.parent / "wiki-eval-fast"
PYTHON = HERE.parent / "memory-experiment-20261119/venv/bin/python"
EVAL = FAST / "release/wiki-memory/eval"
MODEL = "gpt-6-luna"
OLD = FAST / "codex-luna-dev-01"
sys.path.insert(0, str(FAST))
sys.path.insert(0, str(EVAL))


def packed(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True)


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for data in iter(lambda: fh.read(1048576), b""):
            h.update(data)
    return h.hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def save(path, value):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


@contextlib.contextmanager
def db_at(path, readonly=False):
    addr = path.resolve().as_uri() + "?mode=ro" if readonly else str(path)
    with contextlib.closing(sqlite3.connect(addr, uri=readonly, timeout=30)) as db:
        db.row_factory = sqlite3.Row
        with db:
            yield db


def snapshot(root):
    return {p.relative_to(root).as_posix():digest(p) for p in sorted(root.rglob("*")) if p.is_file()}


def init_map(path):
    with db_at(path) as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS invocations(
          id TEXT PRIMARY KEY, auth_sha TEXT NOT NULL UNIQUE, arm TEXT NOT NULL, phase TEXT NOT NULL,
          entered REAL NOT NULL, ended REAL, status TEXT NOT NULL, packet_sha TEXT NOT NULL,
          history_sha TEXT, memory_before TEXT NOT NULL, memory_after TEXT, work_before TEXT NOT NULL,
          metrics TEXT);
        CREATE TABLE IF NOT EXISTS routing(stage TEXT PRIMARY KEY, invocation TEXT NOT NULL UNIQUE);
        """)


def stage(args):
    """Trusted wrapper generates a stage-only relay credential; candidate sees only public packet."""
    raw = sys.stdin.buffer.read()
    packet = json.loads(raw)
    out, cwd = args.out, Path.cwd()
    nonce, token = uuid.uuid4().hex, secrets.token_urlsafe(32)
    auth_sha = hashlib.sha256(token.encode()).hexdigest()
    env = os.environ.copy()
    env["WIKI_EVAL_LOCAL_TOKEN"] = token
    with db_at(out/"receipts.sqlite3") as db:
        db.execute("INSERT INTO invocations(id,auth_sha,arm,phase,entered,status,packet_sha,history_sha,"
                   "memory_before,work_before) VALUES (?,?,?,?,?,'started',?,?,?,?)",
                   (nonce,auth_sha,packet["arm"],packet["phase"],time.time(),hashlib.sha256(raw).hexdigest(),
                    digest(cwd/"session.txt") if packet["phase"]=="ingest" else None,
                    packed(snapshot(cwd/"memory")),packed(snapshot(cwd/"work"))))
    frozen=read(out/"freeze.json")
    extras=frozen.get("adapter_args",[])
    completed = subprocess.run([str(PYTHON),"-B",str(args.adapter),*extras],input=raw,capture_output=True,env=env,cwd=cwd)
    metrics = None
    if not completed.returncode:
        try:
            reply=json.loads(completed.stdout)
            if reply["status"] == "ok":
                metrics=reply["metrics"]
        except (KeyError,TypeError,ValueError):
            pass
    with db_at(out/"receipts.sqlite3") as db:
        db.execute("UPDATE invocations SET ended=?,status=?,metrics=?,memory_after=? WHERE id=?",
                   (time.time(),"ok" if metrics is not None else "error",packed(metrics),
                    packed(snapshot(cwd/"memory")),nonce))
    if metrics is None:
        return 1
    sys.stdout.buffer.write(completed.stdout)
    return 0


def serve(out, provider, budget, busy):
    from governed_proxy import Handler, Relay, PATH_RE, Rejected
    path = out/"receipts.sqlite3"
    init_map(path)
    relay=Relay(path,provider,budget,busy)
    internal = secrets.token_urlsafe(32)
    class Scoped(Handler):
        def dispatch(self):
            header=self.headers.get("Authorization","")
            match=PATH_RE.fullmatch(self.path)
            if not header.startswith("Bearer ") or not match:
                raise Rejected(401,"missing stage credential")
            stage_id,arm,phase,_=match.groups()
            key=hashlib.sha256(header[7:].encode()).hexdigest()
            with db_at(path) as db:
                invocation=db.execute("SELECT id,arm,phase,status FROM invocations WHERE auth_sha=?",(key,)).fetchone()
                if not invocation or tuple(invocation)[1:]!=(arm,phase,"started"):
                    raise Rejected(403,"invalid or closed stage")
                db.execute("INSERT OR IGNORE INTO routing VALUES(?,?)",(stage_id,invocation["id"]))
                r=db.execute("SELECT invocation FROM routing WHERE stage=?",(stage_id,)).fetchone()
                if not r or not hmac.compare_digest(r[0],invocation["id"]):
                    raise Rejected(403,"stage identity mismatch")
            self.headers.replace_header("Authorization","Bearer "+internal)
            return super().dispatch()
    server=ThreadingHTTPServer(("127.0.0.1",0),Scoped)
    server.auth=("Bearer "+internal).encode()
    server.relay=relay
    return server


def baseline(path,split):
    """Verify the historical donor seal; never use it to initialize a candidate."""
    record=read(path/"timing.json")
    base_split=record.get("split",record["benchmark"].split("/")[1])
    b=path/base_split
    cfg=read(b/"parallel-config.json")["canonical_config"]
    sha=digest(b/"ledger.sqlite3")
    if ((b/"ledger.sqlite3.sha256").read_text().strip()!=sha or record["status"]!="complete"
        or record["model_requested"]!=MODEL or cfg["split"]!=base_split):
        raise ValueError("baseline is unsealed, incomplete, or a different model")
    return {"path":str(path),"split":base_split,"host":cfg["adapter"],"ledger_sha256":sha,
            "config_sha256":digest(b/"parallel-config.json"),"summary_sha256":digest(b/"summary.json"),
            "record_sha256":digest(path/"timing.json")},cfg


def plan(args,out):
    from episodes import parallel
    from types import SimpleNamespace
    base,bcfg=baseline(args.baseline,args.split)
    if args.baseline==OLD:
        history=read(OLD/"timing.json")
        if any(digest(FAST/name)!=sha for name,sha in history["file_sha256"].items()):
            raise ValueError("the current baseline host or runner differs from its recorded release")
    if args.baseline_host_id and args.baseline_host_id!=base["host"]:
        raise ValueError("the specified baseline host identity differs from the donor")
    files=[FAST/n for n in ("codex_adapter.py","codex_surface.py","codex_tools.py","governed_proxy.py",
           "budget.py","calibrated-holds.json","release/wiki-memory/wiki.py")]
    files+= [Path(__file__),args.adapter, EVAL/"episodes/parallel.py",EVAL/"episodes/readback.py",
             *args.dependency,Path("/opt/codex/bin/codex"),PYTHON]
    # All Python sources shipped beside a custom entry point are candidate code.
    if args.adapter.parent!=FAST:
        files+=[p for p in args.adapter.parent.glob("*.py") if not p.name.startswith("test")]
    ids={str(p.absolute()):digest(p) for p in files}
    candidate_hash=hashlib.sha256(packed(ids).encode()).hexdigest()
    identity=args.adapter_id or "codex-cli/"+MODEL+"/v2.1/"+candidate_hash[:16]
    argv=[str(PYTHON),"-B",str(HERE/"study.py"),"_stage","--out",str(out),"--adapter",str(args.adapter)]
    cfg,projects=parallel.plan(SimpleNamespace(scenario=args.scenario, arms=args.arms, split=args.split,
                 through=None, pass_env=[], adapter_json=packed(argv), adapter_id=identity))
    if base["split"]==args.split:
        for key in ("protocol","runner","stages"):
            if bcfg[key]!=cfg[key]:
                raise ValueError("baseline v2.1 protocol or scoring code differs")
        for name in projects:
            if name not in bcfg["scenarios"] or cfg["scenarios"][name]!=bcfg["scenarios"][name]:
                raise ValueError("baseline scenario fingerprint mismatch: "+name)
    extras=list(args.adapter_arg)
    if args.adapter.parent.name == "source_wiki" and "--evidence-dir" not in extras:
        extras+=["--evidence-dir",str(out/"stage-evidence")]
    return {"schema":1,"adapter_args":extras,"model":MODEL,"candidate":str(args.adapter),"host":identity,"files":ids,
            "scenario":args.scenario,"split":args.split,"arms":args.arms,"baseline":base,
            "scenario_fingerprints":cfg["scenarios"], "grader_sha256":cfg["runner"],"stages_sha256":cfg["stages"],
            "run_project_order":list(projects),"argv":argv,"runner_sha256":digest(EVAL/"episodes/parallel.py")}


def outcomes(path):
    with db_at(path,True) as db:
        return {(r[0],r[1],r[2],r[3]):r[4] for r in db.execute(
            "SELECT project,arm,pos,event_id,status FROM outcomes")}


def summarize(out,cfg,elapsed):
    split=cfg["split"]; b=out/split
    rpt=read(b/"summary.json") if (b/"summary.json").exists() else {}
    sealed=(b/"ledger.sqlite3.sha256").exists()
    if sealed and (b/"ledger.sqlite3.sha256").read_text().strip()!=digest(b/"ledger.sqlite3"):
        raise ValueError("merged candidate seal mismatch")
    with db_at(out/"receipts.sqlite3",True) as db:
        stages=[dict(r) for r in db.execute("SELECT id,arm,phase,entered,ended,status,packet_sha,history_sha,memory_before,"
            "memory_after,metrics FROM invocations")]
        wires=[dict(r) for r in db.execute("SELECT p.*, m.invocation FROM proxy_calls AS p "
                  "LEFT JOIN routing AS m ON p.stage=m.stage ORDER BY p.started,p.call_id")]
    if any(not r["invocation"] for r in wires):
        raise ValueError("receipt without a wave-owned invocation")
    ids=[r["response_id"] for r in wires if r["response_id"]]
    if len(set(ids))!=len(ids):
        raise ValueError("duplicate provider response identity")
    cost={a:{} for a in cfg["arms"]}
    errors=[]
    if not rpt or not sealed:
        errors.append("unsealed or pending evaluation")
    proofs={p.stem:read(p) for p in (out/"stage-evidence").glob("*.json")}
    if cfg["transport"]=="original-prepaid-api":
        with db_at(FAST/"budget.sqlite3",True) as budget:
            for wire in wires:
                if wire["upper_nanodollars"] is None:
                    continue
                stored=budget.execute("SELECT status,model,response_id,actual_input,actual_output,cost_nanos "
                                      "FROM sends WHERE id=?",(wire["call_id"],)).fetchone()
                wanted=("settled", MODEL, wire["response_id"], wire["input_tokens"], wire["output_tokens"], wire["upper_nanodollars"])
                if not stored or tuple(stored)!=wanted:
                    errors.append("shared budget receipt mismatch "+wire["call_id"])
    for s in stages:
        rec=[r for r in wires if r["invocation"]==s["id"]]
        paid=[r for r in rec if r["status"]=="settled" and r["actual_model"]==MODEL]
        m=json.loads(s["metrics"] or "null") or {}
        local=not rec and s["phase"]=="ingest" and s["history_sha"] and s["memory_after"] and m and all(
            m.get(k)==0 for k in ("input_tokens","output_tokens","tool_calls","nonempty_memory_reads"))
        if local:
            # Content-addressed dedup can leave the same file set if a source already exists.
            after=json.loads(s["memory_after"])
            candidates=[p for p in proofs.values() if p.get("executor")=="source_archive" and p.get("status")=="ok"
                        and p.get("history_sha256")==s["history_sha"] and p.get("packet_sha256")==s["packet_sha"]
                        and not p.get("receipt_ids") and not p.get("tools") and p.get("model") is None]
            if not any(p.get("source_wiki",{}).get("source_sha256")==s["history_sha"] and
                       after.get(p["source_wiki"]["source_path"])==s["history_sha"] for p in candidates):
                local=False
        if paid:
            stage_ids={r["stage"] for r in paid}
            proof=proofs.get(next(iter(stage_ids)),{})
            if (len(stage_ids)!=1 or proof.get("status")!="ok" or proof.get("model")!=MODEL
                or set(proof.get("receipt_ids",[]))!={r["call_id"] for r in paid}):
                errors.append("Codex proof differs from stage receipts "+s["id"])
        if not (s["status"]=="ok" and (local or (len(paid)==len(rec) and paid
                and sum(r["input_tokens"] for r in paid)==m.get("input_tokens")
                and sum(r["output_tokens"] for r in paid)==m.get("output_tokens")))):
            errors.append("incomplete or unmatched invocation "+s["id"])
    for arm in cfg["arms"]:
        for phase,label in (("solve","act"),("ingest","write")):
            arms=[s for s in stages if s["arm"]==arm and s["phase"]==phase]
            rows=[r for r in wires if r["arm"]==arm and r["phase"]==phase]
            paid=[r for r in rows if r["upper_nanodollars"] is not None]
            model_ids={r["actual_model"] for r in paid}
            observed={r["invocation"] for r in rows}
            c={"invocations":len(arms),"model_stages":len(observed),
               "local_stages":sum(s["id"] not in observed and s["status"]=="ok" for s in arms),
               "requests":len(rows),"receipts":len(paid),"models":sorted(model_ids),
               "input_tokens":sum(r["input_tokens"] for r in paid),"output_tokens":sum(r["output_tokens"] for r in paid),
               "upper_nanodollars":sum(r["upper_nanodollars"] for r in paid),
               "unresolved_sends":sum(r["status"] not in ("settled","pre_send_error") for r in rows)}
            ref=rpt.get("arms",{}).get(arm,{}).get("cost",{}).get(label,{})
            c["active_seconds"]=ref.get("wall_seconds_known")
            if sealed and (len(arms)!=ref.get("adapter_completed") or any(
                    c[k]!=(ref.get("metrics",{}).get(k,{}).get("total") or 0) for k in ("input_tokens","output_tokens"))):
                errors.append(f"runner vs receipts mismatch {arm}/{phase}")
            cost[arm][phase]=c
    result={"status":"incomplete" if errors or not rpt.get("all_arms_rankable") else "complete",
            "model_requested":MODEL,"benchmark":f"v2.1/{split}/{cfg['scenario']}","split":split,
            "harness":"Codex CLI","host":cfg["host"],"wall_seconds":elapsed,"cost":cost,
            "scores":{a:r["counts"] for a,r in rpt.get("arms",{}).items()},
            "primary":{a:r["counts"] for a,r in rpt.get("primary",{}).get("arms",{}).items()},
            "errors":errors,"receipt_count":len(ids),"wave_journal":"receipts.sqlite3"}
    if sealed and cfg["baseline"]["split"]==split:
        current=outcomes(b/"ledger.sqlite3")
        other=outcomes(Path(cfg["baseline"]["path"])/split/"ledger.sqlite3")
        paired={}
        for arm in cfg["arms"]:
            for donor in sorted({k[1] for k in other}):
                rows=[]
                for (project,condition,pos,event),score in sorted(current.items()):
                    if condition!=arm:continue
                    original=other.get((project,donor,pos,event))
                    if original in ("pass","wrong") and score in ("pass","wrong"):
                        rows.append({"project":project,"position":pos,"event":event,"candidate":score,"baseline":original})
                paired[f"{arm}/{donor}"]={"paired":len(rows),"gained":sum(r["candidate"]=="pass" and r["baseline"]=="wrong" for r in rows),
                                         "lost":sum(r["candidate"]=="wrong" and r["baseline"]=="pass" for r in rows),"events":rows}
        result["paired"]=paired
    return result


def check_resume(out,existing):
    if existing:
        healthy=out/existing["split"]/"parallel-config.json"
        if not healthy.exists() and (out/existing["split"]).exists():
            raise ValueError("runner did not finish initializing its shard manifest; inspect checkpoint")
    # A parent or worker that survived disconnection may still own the original job.
    roots=sorted((out/existing["split"]).rglob("run.lock")) if existing else []
    for lock_path in roots:
        with lock_path.open("rb") as f:
            fcntl.flock(f,fcntl.LOCK_SH|fcntl.LOCK_NB)


def role_proofs(out):
    """Original host emits proof in its shared directory. Copy only IDs routed by this wave."""
    dest=out/"stage-evidence"
    dest.mkdir(exist_ok=True)
    with db_at(out/"receipts.sqlite3",True) as db:
        ids=[r[0] for r in db.execute("SELECT stage FROM routing")]
    for stage_id in ids:
        if not re.fullmatch(r"[a-fA-F0-9-]{32,36}",stage_id):
            raise ValueError("invalid routed stage identity")
        target=dest/(stage_id+".json")
        old=FAST/"stage-evidence"/target.name
        if not target.exists() and old.exists():
            if read(old).get("stage")!=stage_id:
                raise ValueError("receipt evidence identity mismatch")
            save(target,read(old))


def execute(args, offline=None):
    from budget import Budget, CapacityBusy
    from governed_proxy import OpenAI
    out=args.out.resolve()
    args.adapter=args.adapter.absolute()
    args.baseline=args.baseline.resolve()
    if args.resume:
        if not (out/"freeze.json").is_file():
            raise ValueError("no previously frozen checkpoint at this output")
    else:
        out.mkdir(parents=True,exist_ok=False)
    with (out/"study.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        cfg=plan(args,out)
        cfg["transport"]="offline-fixture" if offline is not None else "original-prepaid-api"
        started=time.time()
        attempts_file=out/"attempts.json"
        attempts=read(attempts_file) if attempts_file.exists() else []
        if args.resume:
            if read(out/"freeze.json")!=cfg:
                raise ValueError("candidate, dependencies, baseline, model, or frozen inputs changed")
            check_resume(out,cfg)
            if (out/"timing.json").is_file() and read(out/"timing.json").get("status")=="complete":
                prior=read(out/"timing.json")
                rechecked=summarize(out,cfg,prior["wall_seconds"])
                if rechecked!=prior:
                    raise ValueError("completed checkpoint differs from sealed summary")
                return prior
        else:
            save(out/"freeze.json",cfg)
        (out/"stage-evidence").mkdir(exist_ok=True)
        attempt={"started":started,"resume":args.resume,"jobs":args.jobs}
        attempts.append(attempt);save(attempts_file,attempts)
        if offline is None:
            if not os.environ.get("OPENAI_API_KEY"):
                raise ValueError("original prepaid API credential is unavailable")
            budget=Budget()
            provider=OpenAI(os.environ["OPENAI_API_KEY"])
        else:
            provider,budget=offline
        server=None
        proc=None
        try:
            server=serve(out,provider,budget,CapacityBusy)
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            env={"PATH":os.environ.get("PATH",os.defpath),"LANG":"C.UTF-8",
                 "WIKI_EVAL_PROXY_URL":"http://127.0.0.1:"+str(server.server_port),
                 "WIKI_EVAL_LOCAL_TOKEN":"replaced-by-stage-wrapper"}
            cmd=[str(PYTHON),"-B",str(EVAL/"episodes/parallel.py"),"--split",cfg["split"],
                 "--scenario",cfg["scenario"],"--arms",*cfg["arms"],"--out",str(out/cfg["split"]),
                 "--jobs",str(args.jobs),"--adapter-id",cfg["host"],"--adapter-json",packed(cfg["argv"]),
                 "--pass-env","WIKI_EVAL_PROXY_URL","--pass-env","WIKI_EVAL_LOCAL_TOKEN"]
            with (out/"runner.log").open("ab") as log:
                proc=subprocess.Popen(cmd,cwd=EVAL,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
                attempt["exit"]=proc.wait()
        finally:
            if proc and proc.poll() is None:
                os.killpg(proc.pid,signal.SIGTERM);proc.wait()
            if server:
                server.shutdown();server.server_close();thread.join()
            close=getattr(budget,"close",None)
            if close:close()
            attempt["ended"]=time.time()
            save(attempts_file,attempts)
        role_proofs(out)
        elapsed=sum(row["ended"]-row["started"] for row in attempts if "ended" in row)
        result=summarize(out,cfg,elapsed)
        save(out/"timing.json",result)
        return result


def parse(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",required=True,type=Path)
    parser.add_argument("--adapter",type=Path,default=FAST/"codex_adapter.py")
    parser.add_argument("--baseline",type=Path,default=OLD,help="Sealed donor run root")
    parser.add_argument("--baseline-host-id",help="Require this historical host identity")
    parser.add_argument("--adapter-id",help="Optional explicit candidate host ID")
    parser.add_argument("--adapter-arg",action="append",default=[],help="One candidate adapter arg, e.g. --adapter-arg=--flag")
    parser.add_argument("--dependency",action="append",type=Path,default=[],help="Additional frozen candidate implementation file")
    parser.add_argument("--split",choices=("dev","confirmation"),default="dev")
    parser.add_argument("--scenario",choices=("all","continuous","travel","feedback"),default="all")
    parser.add_argument("--arms",choices=("wiki","raw","none"),nargs="+",default=["wiki"])
    parser.add_argument("--jobs",type=int,choices=range(1,10),default=3)
    parser.add_argument("--resume",action="store_true")
    return parser.parse_args(argv)


def main():
    if sys.argv[1:2]==["_stage"]:
        ap=argparse.ArgumentParser()
        ap.add_argument("--out",type=Path,required=True);ap.add_argument("--adapter",type=Path,required=True)
        return stage(ap.parse_args(sys.argv[2:]))
    result=execute(parse())
    print(json.dumps({k:v for k,v in result.items() if k not in ("paired","cost")},ensure_ascii=False))
    return 0 if result["status"]=="complete" else 1


if __name__=="__main__":
    try:
        raise SystemExit(main())
    except (ValueError,OSError,sqlite3.Error,RuntimeError) as exc:
        print(f"study stopped: {exc}",file=sys.stderr)
        raise SystemExit(2)
