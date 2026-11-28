#!/usr/bin/env python3
"""Re-score one fresh reader action on a pinned, pre-action v2 development snapshot.

Use a completed original --scenario NAME or --scenario all development run without --through.
Use the capture-time ledger.sqlite3.sha256, or supply the digest saved for an older donor.
A write-side change needs a new donor. No write-side work is performed here.
"""
import argparse
import contextlib
import fcntl
import hashlib
import importlib
import json
import os
from pathlib import Path
import sqlite3
import sys

if __package__:
    from . import run
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from episodes import run
from replay import verify_zip

v1 = run.v1
MODE = "v2-fixed-project-state-reader/1"


def hash_bytes(data):
    return hashlib.sha256(data).hexdigest()


def validate_arm(db, project, arm, actions):
    outcomes = db.execute("SELECT pos,event_id,status FROM outcomes WHERE project=? AND arm=? ORDER BY pos",
                          (project, arm)).fetchall()
    if [(n,e["id"]) for n,e in actions.items()] != [(n,i) for n,i,_ in outcomes] or any(
            s not in ("pass","wrong") for _,_,s in outcomes):
        raise ValueError(f"donor does not have a complete graded original trajectory: {project}/{arm}")
    expected = {("solve", n) for n in actions}
    if arm != "none":
        expected.update(("ingest", n) for n in range(1,max(actions)))
    stored = db.execute("SELECT phase,ordinal,status FROM stages WHERE task=? AND arm=?", (project,arm)).fetchall()
    if {(p,n) for p,n,_ in stored} != expected or any(s!="ok" for _,_,s in stored):
        raise ValueError(f"donor has incomplete or unexpected stage keys: {project}/{arm}")


def donor_info(args, donor, module, events):
    project, arm = args.scenario, args.arm
    dbfile = donor / "ledger.sqlite3"
    with (donor / "run.lock").open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        if any(p.exists() and p.stat().st_size for p in (Path(str(dbfile)+"-wal"), Path(str(dbfile)+"-journal"))):
            raise ValueError("donor ledger has unsealed journal contents")
        expected_hash = args.donor_sha256
        if expected_hash is None:
            sidecar = donor / "ledger.sqlite3.sha256"
            if not sidecar.is_file():
                raise ValueError("missing capture-time SHA-256; supply the trusted original --donor-sha256")
            expected_hash = sidecar.read_text(encoding="ascii").strip()
        file_hash = v1.digest(dbfile)
        if file_hash != expected_hash:
            raise ValueError("donor ledger SHA-256 differs from the pinned original")
        with contextlib.closing(sqlite3.connect(dbfile.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            cfg = json.loads(db.execute("SELECT body FROM config WHERE id=1").fetchone()[0])
            projects = cfg.get("project_order")
            if (cfg.get("protocol") != run.PROTOCOL or cfg.get("runner") != v1.digest(Path(run.__file__)) or
                    cfg.get("stages") != v1.digest(Path(v1.__file__)) or cfg.get("split") != "dev" or
                    cfg.get("through") or projects not in ([project], list(run.SCENARIOS)) or
                    set(cfg["scenarios"]) != set(projects) or arm not in cfg["arms"]):
                raise ValueError("incompatible donor protocol, runner, scenario, split or arm")
            if not args.same_writer_id.strip() or cfg.get("adapter") != args.same_writer_id:
                raise ValueError("immutable writer identity does not match donor")
            _, files = v1.command_identity(cfg["argv"])
            if files != cfg["adapter_files"]:
                raise ValueError("donor writer, command or declared file dependencies changed")
            # Validate every configured project/arm in an all-scenario donor. The
            # single-project donor retains the original selected-arm contract.
            for name in projects:
                model, timeline = module, events
                if name != project:
                    model = importlib.import_module("episodes."+name)
                    timeline = model.build("dev")
                    run.validate(timeline)
                extra = getattr(model, "fingerprint_files", lambda split: [])("dev")
                hashes = {"module":v1.digest(Path(model.__file__)), "events":hash_bytes(v1.dump(timeline).encode()),
                          "extra_sha256":[v1.digest(Path(p)) for p in extra]}
                if hashes != cfg["scenarios"][name]:
                    raise ValueError("project definition or input fingerprints changed: " + name)
                actions = {i:e for i,e in enumerate(timeline,1) if e["kind"]=="act"}
                for member in cfg["arms"] if len(projects)>1 else [arm]:
                    validate_arm(db, name, member, actions)
            selected = [(i,e) for i,e in enumerate(events,1) if e["kind"]=="act" and e["id"]==args.act]
            if len(selected)!=1:
                raise ValueError("unknown action in the requested donor scenario")
            pos,event = selected[0]
            writers = []
            for n,elapsed,metrics,obs in db.execute(
                    "SELECT ordinal,elapsed,metrics,observation FROM stages WHERE task=? AND arm=? AND phase='ingest' "
                    "AND ordinal<? ORDER BY ordinal", (project,arm,pos)):
                writers.append({"pos":n,"phase":"ingest","status":"ok","elapsed":elapsed,
                                "metrics":json.loads(metrics or "{}"),"adapter":json.loads(obs)["executor"]=="adapter"})
            if not writers:
                raise ValueError("selected action has no prior written project state")
            key = (project,arm,"ingest",pos-1)
            snapshot = v1.status_of(db,key)[1]
            verify_zip(snapshot)
    evidence = {"path":str(donor), "ledger_sha256":file_hash,
                "source_config_sha256":hash_bytes(v1.dump(cfg).encode()), "writer":cfg["adapter"],
                "source_task_sha256":cfg["scenarios"][project], "pre_action_stage":list(key), "snapshot_sha256":hash_bytes(snapshot),
                "original_prefix_write_cost":run.phase_costs(writers)}
    return pos, event, snapshot, evidence


def execute(args):
    donor, out = args.donor.resolve(), args.out.resolve()
    if out == donor or donor in out.parents or out in donor.parents:
        raise ValueError("source and output must be distinct, non-nested runs")
    if not args.solver_id.strip() or any(k not in os.environ for k in args.pass_env):
        raise ValueError("missing reader identity or requested environment")
    argv, files = v1.command_identity(json.loads(args.adapter_json))
    module = importlib.import_module("episodes."+args.scenario)
    events = module.build("dev")
    run.validate(events)
    pos,event,memory,source = donor_info(args,donor,module,events)
    cfg = {"mode":MODE,"protocol":run.PROTOCOL,"module_sha256":v1.digest(Path(__file__)),
           "source":source,"scenario":args.scenario,"arm":args.arm,"act":args.act,"pos":pos,
           "reader_id":args.solver_id,"reader_command":argv,"reader_files":files,"pass_env_names":sorted(args.pass_env)}
    out.mkdir(parents=True,exist_ok=True)
    with (out/"run.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if (out/"ledger.sqlite3").exists() or (out/"replay.sqlite3").exists():
            raise ValueError("destination already contains a different run")
        with contextlib.closing(sqlite3.connect(out/"readback.sqlite3")) as db:
            db.executescript(v1.SCHEMA+run.SCHEMA)
            previous = db.execute("SELECT body FROM config WHERE id=1").fetchone()
            if previous and previous[0] != v1.dump(cfg):
                raise ValueError("existing readback binding changed; use another output directory")
            with db:
                db.execute("INSERT OR IGNORE INTO config VALUES(1,?)",(v1.dump(cfg),))
            key = (args.scenario,args.arm,"solve",pos)
            case = {"prompt":event["prompt"]+"\nWrite the requested JSON to answer.json in the work directory.",
                    "inputs":event["inputs"]}
            stage,artifact,problem = v1.run_stage(db,key,argv,args.pass_env,None,memory,case,run.PublicTask)
            if stage=="ok":
                status,_=run.commit_score(db,args.scenario,args.arm,pos,event,artifact,module,"dev")
            else:
                status="unresolved" if stage=="in_flight" else "adapter_error"
            elapsed,metrics = db.execute("SELECT elapsed,metrics FROM stages WHERE task=? AND arm=? AND phase=? AND ordinal=?",key).fetchone()
            row={"elapsed":elapsed,"metrics":json.loads(metrics or "{}"),"adapter":True,"status":stage}
            report={"mode":MODE,"scenario":args.scenario,"arm":args.arm,"act":args.act,"status":status,
                    "source":source,"reader_id":args.solver_id,"new_ingest_stages":0,
                    "new_solve_cost":run.phase_costs([row]),"problem":problem}
            temp=out/"readback-summary.json.tmp"
            temp.write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
            temp.replace(out/"readback-summary.json")
            return report


def parse(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--donor",type=Path,required=True)
    p.add_argument("--donor-sha256",help="override ledger.sqlite3.sha256 with the known original digest")
    p.add_argument("--scenario",choices=run.SCENARIOS,required=True)
    p.add_argument("--act",required=True)
    p.add_argument("--arm",choices=("raw","wiki"),required=True)
    p.add_argument("--same-writer-id",required=True)
    p.add_argument("--adapter-json",required=True)
    p.add_argument("--solver-id",required=True)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--pass-env",action="append",default=[])
    return p.parse_args(argv)


if __name__=="__main__":
    try:
        result=execute(parse())
    except (ValueError,OSError,sqlite3.Error) as exc:
        print(str(exc),file=sys.stderr)
        sys.exit(2)
    print(json.dumps({k:result[k] for k in ("mode","scenario","act","arm","status","new_ingest_stages")}))
    sys.exit(0 if result["status"] in ("pass","wrong") else 1)
