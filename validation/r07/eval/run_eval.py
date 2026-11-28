#!/usr/bin/env python3
"""Run paired, independent agent sessions against the pinned transfer-task suite."""
import argparse
import contextlib
import fcntl
import hashlib
import io
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import zipfile

ARMS = ("none", "raw", "wiki")
PROTOCOL = "wiki-memory-eval/1"
METRICS = ("input_tokens", "output_tokens", "tool_calls", "nonempty_memory_reads")
INGEST_PROMPT = ("A session has ended. Maintain useful project memory for future work. "
                 "Read the completed session at history_file. Keep the project entry at memory/INDEX.md.")
SCHEMA = """
CREATE TABLE IF NOT EXISTS config (id INTEGER PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS stages (
    task TEXT, arm TEXT, phase TEXT, ordinal INTEGER, status TEXT NOT NULL,
    request TEXT, started REAL, elapsed REAL, metrics TEXT, observation TEXT,
    snapshot BLOB, problem TEXT, PRIMARY KEY (task, arm, phase, ordinal)
);
CREATE TABLE IF NOT EXISTS results (
    task TEXT, arm TEXT, status TEXT NOT NULL, problem TEXT,
    PRIMARY KEY (task, arm)
);
"""


def dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tree_size(root):
    return sum(p.stat().st_size for p in root.rglob("*") if p.is_file() and not p.is_symlink())


def snapshot(root):
    if root.is_symlink() or not root.is_dir():
        raise ValueError("snapshot root must be an ordinary directory")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(root.rglob("*")):
            if path.is_symlink() or not (path.is_dir() or path.is_file()):
                raise ValueError("snapshot contains a non-regular entry")
            archive.write(path, path.relative_to(root))
    return buffer.getvalue()


def restore(blob, root):
    root.mkdir(parents=True, exist_ok=True)
    if blob:
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            archive.extractall(root)  # Entries were created by snapshot() from relative paths.


def command_identity(argv):
    if not isinstance(argv, list) or not argv or not all(isinstance(arg, str) for arg in argv):
        raise ValueError("adapter-json must be a nonempty JSON array of command arguments")
    executable = shutil.which(argv[0])
    if not executable or not Path(executable).is_file():
        raise ValueError("adapter executable unavailable")
    argv = [str(Path(executable).absolute()), *argv[1:]]
    for n in range(1, len(argv)):
        if Path(argv[n]).is_file():
            argv[n] = str(Path(argv[n]).absolute())
    files = {p: digest(Path(p)) for p in argv if Path(p).is_file()}
    return argv, files


def launch_adapter(argv, request, cwd, pass_env):
    env = {"PATH": os.environ.get("PATH", os.defpath), "LANG": "C.UTF-8",
           "HOME": str(cwd / "home"), "TMPDIR": str(cwd / "tmp"), "PYTHONDONTWRITEBYTECODE": "1"}
    for name in pass_env:
        env[name] = os.environ[name]
    for directory in ("home", "tmp"):
        (cwd / directory).mkdir()
    process = subprocess.run(argv, input=dump(request), text=True, encoding="utf-8",
                             capture_output=True, cwd=cwd, env=env, check=False)
    if process.returncode:
        raise ValueError(f"adapter exit {process.returncode}")
    try:
        reply = json.loads(process.stdout)
    except (json.JSONDecodeError, UnicodeError) as exc:
        raise ValueError("adapter did not return one JSON object") from exc
    if not isinstance(reply, dict) or reply.get("status") != "ok":
        raise ValueError("adapter did not confirm success")
    metrics = reply.get("metrics", {})
    if not isinstance(metrics, dict):
        raise ValueError("adapter metrics must be an object")
    known = {}
    for key in METRICS:
        if key in metrics and metrics[key] is not None:
            value = metrics[key]
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError("invalid adapter metric " + key)
            known[key] = value
    return known


def status_of(db, key):
    return db.execute("SELECT status, snapshot, problem FROM stages "
                      "WHERE task=? AND arm=? AND phase=? AND ordinal=?", key).fetchone()


def run_stage(db, key, argv, pass_env, history, previous_memory, case, suite):
    existing = status_of(db, key)
    if existing:
        return existing
    _, arm, phase, ordinal = key
    solving = phase == "solve"
    with tempfile.TemporaryDirectory(prefix="wiki-eval-session-") as temp:
        cwd = Path(temp)
        memory = cwd / "memory"
        work = cwd / "work"
        restore(previous_memory, memory)
        if arm == "wiki" and previous_memory is None:
            (memory / "INDEX.md").write_text("# Project INDEX\n", encoding="utf-8")
        work.mkdir()
        if solving:
            suite.stage_task(case, work)
        else:
            (cwd / "session.txt").write_bytes(history.encode("utf-8"))
        index = "memory/INDEX.md" if (memory / "INDEX.md").is_file() else None
        request = {"protocol": PROTOCOL, "phase": phase, "arm": arm, "memory_dir": "memory",
                   "work_dir": "work", "prompt": case["prompt"] if solving else INGEST_PROMPT,
                   "index": index}
        if not solving:
            request["history_file"] = "session.txt"
        scripted = arm == "raw" and not solving
        observation = {"executor": "verbatim-copy" if scripted else "adapter", "request_bytes": len(dump(request).encode()), "work_bytes_available": tree_size(work),
                       "memory_bytes_available": tree_size(memory), "history_bytes_available":
                       0 if solving else len(history.encode())}
        with db:
            db.execute("INSERT INTO stages(task,arm,phase,ordinal,status,request,started,observation) "
                       "VALUES(?,?,?,?,'in_flight',?,?,?)", (*key, dump(request), time.time(), dump(observation)))
        started = time.monotonic()
        metrics = {}
        output = None
        problem = None
        try:
            if scripted:
                metrics = dict.fromkeys(METRICS, 0)
                # This arm stores the original transcript without consulting a model.
                name = f"session-{ordinal:03}.txt"
                (memory / name).write_bytes((cwd / "session.txt").read_bytes())
                with (memory / "INDEX.md").open("a", encoding="utf-8") as index_file:
                    index_file.write(f"{name}\n")
            else:
                metrics = launch_adapter(argv, request, cwd, pass_env)
            observation["output_tree_bytes"] = tree_size(work if solving else memory)
            output = snapshot(work if solving else memory)
            status = "ok"
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            status, problem = "error", str(exc)
        with db:
            db.execute("UPDATE stages SET status=?,elapsed=?,metrics=?,observation=?,snapshot=?,problem=? "
                       "WHERE task=? AND arm=? AND phase=? AND ordinal=?",
                       (status, time.monotonic() - started, dump(metrics), dump(observation), output, problem, *key))
        return status, output, problem


def run_case(db, case, arm, argv, env, suite):
    task = case["id"]
    if db.execute("SELECT 1 FROM results WHERE task=? AND arm=?", (task, arm)).fetchone():
        return
    memory, status, problem = None, "ok", None
    if arm != "none":
        for n, history in enumerate(suite.read_histories(case), start=1):
            status, memory, problem = run_stage(db, (task, arm, "ingest", n), argv, env, history,
                                                memory, case, suite)
            if status != "ok":
                break
    if status == "ok":
        status, product, problem = run_stage(db, (task, arm, "solve", 1), argv, env, None, memory, case, suite)
    if status == "in_flight":
        # The prior host may have completed external work. Reissuing the request could duplicate it.
        return
    if status == "ok":
        with tempfile.TemporaryDirectory(prefix="wiki-eval-grade-") as temp:
            work = Path(temp)
            restore(product, work)
            if not (work / case["artifact"]).is_file():
                status = "missing"
            else:
                try:
                    if hasattr(suite, "grade_detail"):
                        passed, problem = suite.grade_detail(case, work)
                    else:
                        passed = suite.grade_task(case, work)
                    if type(passed) is not bool:
                        raise ValueError("grader result must be Boolean")
                    status = "pass" if passed else "wrong"
                except Exception as exc:
                    status, problem = "grader_error", f"{type(exc).__name__}: {exc}"
    with db:
        db.execute("INSERT INTO results VALUES(?,?,?,?)", (task, arm, status, problem))


def summarize(db, cases, arms):
    results = {(t, a): (s, p) for t, a, s, p in db.execute("SELECT * FROM results")}
    stats = {}
    details = []
    for arm in arms:
        counts = {s: 0 for s in ("pass", "wrong", "missing", "error", "grader_error", "unresolved", "pending")}
        phase_stats = {}
        for case in cases:
            task = case["id"]
            key = (task, arm)
            if key in results:
                status, problem = results[key]
            else:
                active = db.execute("SELECT phase,ordinal FROM stages WHERE task=? AND arm=? AND status='in_flight'",
                                    key).fetchone()
                status, problem = ("unresolved", f"{active[0]} {active[1]}") if active else ("pending", None)
            counts[status] += 1
            details.append({"task": task, "arm": arm, "status": status, "detail": problem})
        for phase in ("ingest", "solve"):
            calls = db.execute("SELECT metrics,elapsed,observation FROM stages WHERE arm=? AND phase=?",
                               (arm, phase)).fetchall()
            metrics = {}
            for key in METRICS:
                known = [m[key] for m in (json.loads(c[0] or "{}") for c in calls) if key in m]
                metrics[key] = {"total": sum(known) if known else None, "reported_stages": len(known)}
            elapsed = [c[1] for c in calls if c[1] is not None]
            measured = [json.loads(c[2]) for c in calls]
            bytes_totals = {k: sum(m[k] for m in measured if k in m) for k in
                            ("request_bytes", "work_bytes_available", "memory_bytes_available",
                             "history_bytes_available", "output_tree_bytes")}
            phase_stats[phase] = {"stages": len(calls), "wall_seconds": sum(elapsed),
                                  "timed_stages": len(elapsed), "metrics": metrics,
                                  "available_bytes_summed_over_stages": bytes_totals}
        graded = counts["pass"] + counts["wrong"]
        stats[arm] = {"counts": counts, "pass_rate_graded": counts["pass"] / graded if graded else None,
                      "graded": graded, "assigned": len(cases),
                      "passes_per_assigned": counts["pass"] / len(cases),
                      "rankable": graded == len(cases), "phases": phase_stats}
    pairs = {}
    for n, a in enumerate(arms):
        for b in arms[n+1:]:
            cross = {"both_pass": 0, "both_wrong": 0, "left_only_pass": 0, "right_only_pass": 0, "unpaired": 0}
            for case in cases:
                x, y = (results.get((case["id"], t), ("pending",))[0] for t in (a, b))
                if x not in ("pass", "wrong") or y not in ("pass", "wrong"):
                    bucket = "unpaired"
                elif x == y:
                    bucket = "both_" + x
                else:
                    bucket = "left_only_pass" if x == "pass" else "right_only_pass"
                cross[bucket] += 1
            pairs[a + "_vs_" + b] = cross
    return {"arms": stats, "paired": pairs, "tasks": details,
            "all_arms_rankable": all(item["rankable"] for item in stats.values())}


def execute(args, suite):
    argv, files = command_identity(json.loads(args.adapter_json))
    arms = args.arms
    if len(arms) != len(set(arms)):
        raise ValueError("duplicate arms")
    cases = suite.load_cases(split=args.split)
    if args.case:
        selected = set(args.case)
        if selected.difference(c["id"] for c in cases):
            raise ValueError("case is not in the selected split")
        cases = [c for c in cases if c["id"] in selected]
    if not cases or len({c["id"] for c in cases}) != len(cases):
        raise ValueError("expected unique nonempty task selection")
    if any(k not in os.environ for k in args.pass_env):
        raise ValueError("explicitly requested host environment variable is absent")
    config = {"protocol": PROTOCOL, "runner_sha256": digest(Path(__file__)), "split": args.split,
              "tasks": {c["id"]: suite.case_fingerprint(c) for c in cases},
              "order": [c["id"] for c in cases], "arms": arms, "argv": argv,
              "adapter_files": files, "adapter_id": args.adapter_id, "pass_env_names": sorted(args.pass_env)}
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    with (out / "run.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("another process owns this run directory") from exc
        with contextlib.closing(sqlite3.connect(out / "ledger.sqlite3")) as db:
            db.executescript(SCHEMA)
            stored = db.execute("SELECT body FROM config WHERE id=1").fetchone()
            if stored and stored[0] != dump(config):
                raise ValueError("config, code, adapter or dataset differs; use a new output directory")
            with db:
                db.execute("INSERT OR IGNORE INTO config VALUES(1,?)", (dump(config),))
            def publish_summary():
                report = summarize(db, cases, arms)
                report["protocol"] = PROTOCOL
                report["adapter_id"] = args.adapter_id
                temp = out / "summary.json.tmp"
                temp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                os.replace(temp, out / "summary.json")
                return report

            # SQLite is authoritative, even if the process is killed before a summary rename.
            publish_summary()
            try:
                for n, case in enumerate(cases):
                    for arm in (arms[n % len(arms):] + arms[:n % len(arms)]):
                        run_case(db, case, arm, argv, args.pass_env, suite)
                        publish_summary()
            finally:
                report = publish_summary()
    return report


def parse(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adapter-json", required=True, help="JSON argv for a trusted adapter")
    parser.add_argument("--adapter-id", required=True, help="pinned adapter, model/config and dependency version")
    parser.add_argument("--out", "--run-dir", type=Path, required=True)
    parser.add_argument("--split", choices=("smoke", "dev", "confirmation", "all"), default="smoke")
    parser.add_argument("--arms", nargs="+", choices=ARMS, default=list(ARMS))
    parser.add_argument("--case", action="append", default=[])
    parser.add_argument("--pass-env", action="append", default=[], metavar="NAME",
                        help="explicitly inherit this environment variable; never saved in the ledger")
    return parser.parse_args(argv)


def main():
    args = parse()
    import suite
    try:
        report = execute(args, suite)
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps({a: s["counts"] for a, s in report["arms"].items()}, ensure_ascii=False))
    return int(any(r["status"] not in ("pass", "wrong") for r in report["tasks"]))


if __name__ == "__main__":
    raise SystemExit(main())
