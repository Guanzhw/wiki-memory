#!/usr/bin/env python3
"""Shard a frozen v2 run by scenario and arm, then publish a standard v2 donor ledger."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import contextlib
import fcntl
import hashlib
import importlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time

if __package__:
    from . import run, readback
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from episodes import run, readback
v1 = run.v1
TABLES = ("stages", "outcomes", "public_posts", "results")


def store(path, value):
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def plan(args):
    names = list(run.SCENARIOS) if args.scenario == "all" else [args.scenario]
    if len(set(args.arms)) != len(args.arms) or (args.through and len(names) != 1):
        raise ValueError("duplicate arms or an ambiguous --through")
    if any(key not in os.environ for key in args.pass_env):
        raise ValueError("requested environment variable unavailable")
    argv, files = v1.command_identity(json.loads(args.adapter_json))
    projects, hashes = {}, {}
    for name in names:
        module = importlib.import_module("episodes." + name)
        events = module.build(args.split)
        run.validate(events)
        extra = getattr(module, "fingerprint_files", lambda split: [])(args.split)
        hashes[name] = {"module": v1.digest(Path(module.__file__)),
                        "events": hashlib.sha256(v1.dump(events).encode()).hexdigest(),
                        "extra_sha256": [v1.digest(Path(p)) for p in extra]}
        if args.through:
            positions = [i for i,e in enumerate(events,1) if e["kind"] == "act" and e["id"] == args.through]
            if not positions:
                raise ValueError("unknown action for --through")
            events = events[:positions[0]]
        projects[name] = (module, events)
    cfg = {"protocol": run.PROTOCOL, "split": args.split, "through": args.through, "arms": args.arms,
           "project_order": names, "scenarios": hashes, "runner": v1.digest(Path(run.__file__)),
           "stages": v1.digest(Path(v1.__file__)), "adapter": args.adapter_id, "argv": argv,
           "adapter_files": files, "pass_env_names": sorted(args.pass_env)}
    return cfg, projects


def shard_config(cfg, project, arm):
    return {**cfg, "project_order": [project], "arms": [arm],
            "scenarios": {project: cfg["scenarios"][project]}}


def positions(events):
    return {pos:e for pos,e in enumerate(events, 1) if e["kind"] == "act"}


def validate_db(db, job, cfg, acts):
    project, arm = job
    row = db.execute("SELECT body FROM config WHERE id=1").fetchone()
    if row != (v1.dump(shard_config(cfg, *job)),):
        raise ValueError(f"shard identity changed: {job}")
    if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise ValueError(f"damaged shard: {job}")
    stages = {}
    for name, condition, phase, pos, status, has_blob in db.execute(
            "SELECT task,arm,phase,ordinal,status,snapshot IS NOT NULL FROM stages"):
        if (name,condition) != job or phase not in ("solve", "ingest") or (phase,pos) in stages:
            raise ValueError(f"unexpected or duplicate stage: {job}")
        if (phase == "solve" and pos not in acts) or (phase == "ingest" and
                (arm == "none" or pos < 1 or pos >= max(acts))):
            raise ValueError(f"unexpected stage position: {job}")
        if status not in ("ok", "error", "in_flight") or (status == "ok") != bool(has_blob):
            raise ValueError(f"invalid stage state: {job}")
        stages[phase,pos] = status
    outcomes = {}
    for name, condition, pos, event, status in db.execute("SELECT project,arm,pos,event_id,status FROM outcomes"):
        if ((name,condition) != job or pos in outcomes or pos not in acts or acts[pos]["id"] != event
                or stages.get(("solve",pos)) != "ok"):
            raise ValueError(f"unexpected or duplicate outcome: {job}")
        outcomes[pos] = status
    posts = set()
    for name,condition,pos in db.execute("SELECT project,arm,pos FROM public_posts"):
        if (name,condition) != job or pos in posts or pos == max(acts) or outcomes.get(pos) not in ("pass","wrong"):
            raise ValueError(f"unexpected public post: {job}")
        posts.add(pos)
    if db.execute("SELECT 1 FROM results LIMIT 1").fetchone():
        raise ValueError("found a v1 result in a v2 trajectory")
    # An interrupted run may stop at a prefix. An interior hole is never replay-safe.
    seen_gap = False
    def check(present, success):
        nonlocal seen_gap
        if seen_gap and present:
            raise ValueError(f"non-prefix checkpoint, refusing to replay: {job}")
        if not success:
            seen_gap = True
    for pos in range(1, max(acts)+1):
        if pos in acts:
            status = stages.get(("solve",pos))
            check(status is not None, status == "ok")
            outcome = outcomes.get(pos)
            check(outcome is not None, outcome in ("pass","wrong","malformed","missing"))
            if outcome in ("malformed","missing"):
                continue
            if pos < max(acts):
                check(pos in posts, pos in posts)
        if arm != "none" and pos < max(acts):
            status = stages.get(("ingest",pos))
            check(status is not None, status == "ok")
    complete = len(outcomes) == len(acts) and all(s in ("pass","wrong") for s in outcomes.values())
    if complete:
        readback.validate_arm(db, project, arm, acts)
    return complete


def verified_shard(path, job, cfg, acts):
    ledger = path/"ledger.sqlite3"
    if not ledger.is_file():
        raise ValueError(f"missing existing shard checkpoint: {job}")
    sealed = path/"ledger.sqlite3.sha256"
    if sealed.exists() and sealed.read_text().strip() != v1.digest(ledger):
        raise ValueError(f"shard checksum mismatch: {job}")
    return sqlite3.connect(ledger.resolve().as_uri() + "?mode=ro", uri=True)


def worker(out, job, args, cfg):
    project, arm = job
    cmd = [sys.executable, "-B", str(Path(run.__file__)), "--scenario", project, "--arms", arm,
           "--split", args.split, "--out", str(out), "--adapter-id", args.adapter_id,
           "--adapter-json", v1.dump(cfg["argv"])]
    if args.through:
        cmd.extend(["--through", args.through])
    for name in args.pass_env:
        cmd.extend(["--pass-env", name])
    start = time.monotonic()
    result = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {"exit_code": result.returncode, "elapsed_seconds": time.monotonic()-start}


def merge(out, cfg, projects, jobs, state):
    with tempfile.TemporaryDirectory(prefix=".merge-", dir=out) as stage:
        merged = Path(stage)/"ledger.sqlite3"
        with contextlib.closing(sqlite3.connect(merged)) as dst:
            dst.executescript(v1.SCHEMA + run.SCHEMA)
            dst.execute("INSERT INTO config VALUES (1,?)", (v1.dump(cfg),))
            diagnostics = {}
            for job, path in jobs.items():
                project, arm = job
                with (path/"run.lock").open("a") as shard_lock:
                    fcntl.flock(shard_lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
                    with contextlib.closing(verified_shard(path, job, cfg, positions(projects[project][1]))) as src:
                        validate_db(src, job, cfg, positions(projects[project][1]))
                        for table in TABLES:
                            reader = src.execute(f"SELECT * FROM {table}")
                            cols = ",".join("?" for _ in reader.description)
                            dst.executemany(f"INSERT INTO {table} VALUES ({cols})", reader)
                if project in ("feedback","travel") and (path/"summary.json").is_file():
                    field = project + "_diagnostics"
                    shard_report = json.loads((path/"summary.json").read_text())
                    diagnostics.setdefault(field, {})[arm] = shard_report[field][arm]
            dst.commit()
            report = run.collect(dst, projects, cfg["arms"])
            report.update(diagnostics)
            report.update(split=cfg["split"], adapter_id=cfg["adapter"], through=cfg["through"])
        # run.lock excludes the original runner and every readback consumer during publication.
        (out/"ledger.sqlite3.sha256").unlink(missing_ok=True)
        os.replace(merged, out/"ledger.sqlite3")
        store(out/"summary.json", report)
        if report["all_arms_rankable"] and not any(w["exit_code"] for w in state["workers"].values()):
            sidecar = out/"ledger.sqlite3.sha256"
            tmp = sidecar.with_suffix(".tmp")
            tmp.write_text(v1.digest(out/"ledger.sqlite3") + "\n", encoding="ascii")
            tmp.replace(sidecar)
        return report


def execute(args):
    begin, started = time.monotonic(), time.time()
    if not 1 <= args.jobs <= 9:
        raise ValueError("jobs must be between 1 and 9")
    cfg, projects = plan(args)
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    jobs = {(p,a):out/"workers"/p/a for p in projects for a in args.arms}
    bind = {"wrapper_sha256": v1.digest(Path(__file__)), "canonical_config": cfg}
    meta = out/"parallel-config.json"
    status_path = out/"parallel-status.json"
    with (out/"run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if meta.exists():
            if json.loads(meta.read_text()) != bind:
                raise ValueError("frozen configuration changed; use another output")
        else:
            if set(out.iterdir()) - {out/"run.lock"}:
                raise ValueError("output contains an unrelated run")
            # Pre-create and bind all shard databases before dispatching any model request.
            for job,path in jobs.items():
                path.mkdir(parents=True)
                with contextlib.closing(sqlite3.connect(path/"ledger.sqlite3")) as db:
                    db.executescript(v1.SCHEMA + run.SCHEMA)
                    with db:
                        db.execute("INSERT INTO config VALUES (1,?)", (v1.dump(shard_config(cfg,*job)),))
            store(meta, bind)
        previous = json.loads(status_path.read_text()) if status_path.exists() else {}
        state = {"jobs": args.jobs, "first_started_at": previous.get("first_started_at", started),
                 "workers": {}, "attempts": previous.get("attempts", [])}
        pending = []
        for job,path in jobs.items():
            with (path/"run.lock").open("a") as shard_lock:
                fcntl.flock(shard_lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
                with contextlib.closing(verified_shard(path,job,cfg,positions(projects[job[0]][1]))) as db:
                    done = validate_db(db,job,cfg,positions(projects[job[0]][1]))
            if done and (path/"ledger.sqlite3.sha256").is_file() and (path/"summary.json").is_file():
                state["workers"]["/".join(job)] = {"exit_code": 0, "cached": True}
            else:
                pending.append(job)
        sealed = out/"ledger.sqlite3.sha256"
        if sealed.exists():
            if pending or sealed.read_text().strip() != v1.digest(out/"ledger.sqlite3"):
                raise ValueError("published ledger or source checkpoint changed")
            if previous.get("complete") and (out/"summary.json").is_file():
                return json.loads((out/"summary.json").read_text())
        attempt = {"started_at": started, "scheduled": len(pending)}
        state["attempts"].append(attempt)
        store(status_path, state)
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            futures = {pool.submit(worker,jobs[job],job,args,cfg):job for job in pending}
            for future in as_completed(futures):
                job = futures[future]
                state["workers"]["/".join(job)] = future.result()
                store(status_path, state)
        report = merge(out, cfg, projects, jobs, state)
        state["complete"] = sealed.is_file()
        state["assigned"] = len(report["actions"])
        state["graded"] = sum(a["graded"] for a in report["arms"].values())
        state["adapter_completed"] = sum(a["cost"][phase]["adapter_completed"]
                                         for a in report["arms"].values() for phase in ("act","write"))
        attempt["wall_seconds"] = time.monotonic()-begin
        state["last_attempt_wall_seconds"] = attempt["wall_seconds"]
        state["elapsed_since_first_start_seconds"] = time.time()-state["first_started_at"]
        store(status_path, state)
        return report


def parse(argv=None):
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("--jobs", type=int, default=9)
    extra, rest = p.parse_known_args(argv)
    args = run.parse(rest)
    args.jobs = extra.jobs
    return args


if __name__ == "__main__":
    try:
        args = parse()
        report = execute(args)
        print(json.dumps({k:v["counts"] for k,v in report["arms"].items()}))
        sys.exit(0 if (args.out/"ledger.sqlite3.sha256").is_file() else 1)
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(2)
