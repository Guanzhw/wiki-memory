#!/usr/bin/env python3
"""Evaluate a sequence of project tasks using one portable memory per arm."""
import argparse
from collections import Counter, defaultdict
import contextlib
import fcntl
import hashlib
import importlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import sqlite3
import sys
import time
import zipfile

EVAL_ROOT = Path(__file__).resolve().parents[1]
if str(EVAL_ROOT) not in sys.path:
    sys.path.insert(0, str(EVAL_ROOT))
import run_eval as v1

SCENARIOS = ("continuous", "feedback", "travel")
SPLITS = ("dev", "confirmation")
PROTOCOL = "wiki-memory-trajectory/2"
SCHEMA = """
CREATE TABLE IF NOT EXISTS outcomes (
 project TEXT, arm TEXT, pos INTEGER, event_id TEXT, status TEXT,
 answer TEXT, detail TEXT, graded_at REAL, grade_elapsed REAL,
 PRIMARY KEY(project, arm, pos)
);
CREATE TABLE IF NOT EXISTS public_posts (
 project TEXT, arm TEXT, pos INTEGER, body TEXT, recorded_at REAL,
 PRIMARY KEY(project, arm, pos)
);
"""


def safe_name(name):
    path = PurePosixPath(name)
    if (not name or path.is_absolute() or name != str(path) or ".." in path.parts or
            name in (".", "answer.json")):
        raise ValueError(f"invalid public input filename: {name!r}")
    return path


def validate(events):
    if not isinstance(events, list) or not events:
        raise ValueError("scenario must provide an ordered event list")
    ids = set()
    for event in events:
        if not isinstance(event.get("id"), str) or not event["id"] or event["id"] in ids:
            raise ValueError("expected unique event IDs")
        ids.add(event["id"])
        if event["kind"] == "observe":
            if not isinstance(event.get("text"), str):
                raise ValueError("observation must be text")
        elif event["kind"] == "act":
            if not isinstance(event.get("prompt"), str) or not isinstance(event.get("inputs"), dict):
                raise ValueError("action requires a prompt and an input map")
            for name, body in event["inputs"].items():
                safe_name(name)
                if not isinstance(body, str):
                    raise ValueError("input must be text")
        else:
            raise ValueError("unknown event kind")
    if not any(e["kind"] == "act" for e in events):
        raise ValueError("scenario contains no action")


class PublicTask:
    @staticmethod
    def stage_task(case, work):
        for name, body in case["inputs"].items():
            path = work / safe_name(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body.encode("utf-8"))


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("ambiguous JSON key")
        result[key] = value
    return result


def valid_number(value):
    raise ValueError(f"invalid JSON numeric value {value}")


def commit_score(db, project, arm, pos, event, archive, module, split):
    key = (project, arm, pos)
    row = db.execute("SELECT status,answer FROM outcomes WHERE project=? AND arm=? AND pos=?", key).fetchone()
    if row:
        return row
    start = time.monotonic()
    answer = detail = None
    with zipfile.ZipFile(io.BytesIO(archive)) as work:
        if "answer.json" not in work.namelist():
            status = "missing"
        else:
            try:
                parsed = json.loads(work.read("answer.json").decode("utf-8"), parse_constant=valid_number, object_pairs_hook=unique_fields)
                answer = v1.dump(parsed)
            except (UnicodeError, ValueError, RecursionError):
                status = "malformed"
            else:
                try:
                    passed, detail = module.grade(event["id"], parsed, split)
                    if type(passed) is not bool or not isinstance(detail, str):
                        raise ValueError("expected (bool, str) from grader")
                    status = "pass" if passed else "wrong"
                except Exception as exc:
                    status, detail = "grader_error", type(exc).__name__ + ": " + str(exc)
    with db:
        db.execute("INSERT INTO outcomes VALUES(?,?,?,?,?,?,?,?,?)",
                   (*key, event["id"], status, answer, detail, time.time(), time.monotonic()-start))
    return status, answer


def post_after_submission(db, project, arm, pos, event, answer, module, split):
    key = (project, arm, pos)
    row = db.execute("SELECT body FROM public_posts WHERE project=? AND arm=? AND pos=?", key).fetchone()
    if row:
        return row[0]
    # Hosts get only the submitted deliverable and the scenario's explicit public response.
    # The private grader reason/result is never a part of this packet.
    parsed = json.loads(answer)
    feedback = module.feedback(event["id"], parsed, split)
    if feedback is not None and not isinstance(feedback, str):
        raise ValueError("public feedback must be str or None")
    packet = {"past_task": event["prompt"], "past_inputs": event["inputs"], "own_submission": parsed}
    if feedback is not None:
        packet["observed_feedback"] = feedback
    body = v1.dump(packet)
    with db:
        db.execute("INSERT INTO public_posts VALUES(?,?,?,?,?)", (*key, body, time.time()))
    return body


def trajectory(db, project, module, events, args, argv):
    memory = dict.fromkeys(args.arms)
    blocked = set()
    last_action = max(i for i,e in enumerate(events, 1) if e["kind"] == "act")
    for pos, event in enumerate(events[:last_action], 1):
        for arm in args.arms:
            if arm in blocked:
                continue
            if event["kind"] == "act":
                stage = (project, arm, "solve", pos)
                case = {"prompt": event["prompt"] + "\nWrite the requested JSON to answer.json in the work directory.",
                        "inputs": event["inputs"]}
                status, work, _ = v1.run_stage(db, stage, argv, args.pass_env, None, memory[arm], case, PublicTask)
                if status != "ok":
                    blocked.add(arm)
                    continue
                outcome, answer = commit_score(db, project, arm, pos, event, work, module, args.split)
                if outcome in ("missing", "malformed"):
                    continue
                if outcome not in ("pass", "wrong"):
                    blocked.add(arm)
                    continue
                if pos == last_action:
                    continue
                observation = post_after_submission(db, project, arm, pos, event, answer, module, args.split)
            else:
                observation = event["text"]
            # No-memory observes the same environment, but has no retained context at the next fresh solve.
            if arm == "none":
                continue
            stage = (project, arm, "ingest", pos)
            status, newer, _ = v1.run_stage(db, stage, argv, args.pass_env, observation, memory[arm], {}, PublicTask)
            if status == "ok":
                memory[arm] = newer
            else:
                blocked.add(arm)


def phase_costs(rows):
    times = [r["elapsed"] for r in rows if r["elapsed"] is not None]
    metrics = {}
    for k in v1.METRICS:
        known = [r["metrics"][k] for r in rows if k in r["metrics"]]
        metrics[k] = {"total": sum(known) if known or not rows else None, "reported_stages": len(known)}
    return {"stages": len(rows), "adapter_started": sum(r["adapter"] for r in rows),
            "adapter_completed": sum(r["adapter"] and r["status"]=="ok" for r in rows),
            "wall_seconds_known": sum(times), "timed_stages": len(times), "metrics": metrics}


def costs(rows):
    return {k: phase_costs([r for r in rows if r["phase"]==p]) for k,p in (("write","ingest"),("act","solve"))}


def collect(db, projects, arms):
    stats = {arm: Counter() for arm in arms}
    all_costs = defaultdict(list)
    details = []
    by_task = defaultdict(dict)
    for project, (_, events) in projects.items():
        act_positions = [i for i,e in enumerate(events, 1) if e["kind"]=="act"]
        for arm in arms:
            rows = db.execute("SELECT phase,ordinal,status,elapsed,metrics,observation,problem FROM stages "
                              "WHERE task=? AND arm=? ORDER BY ordinal, phase DESC",(project,arm))
            stages = []
            for phase, pos, status, elapsed, metrics, obs, problem in rows:
                charge = pos if phase=="solve" else next(i for i in act_positions if i>pos)
                stages.append({"phase":phase,"pos":pos,"charge":charge,"status":status,"elapsed":elapsed,
                               "metrics":json.loads(metrics or "{}"),"adapter":json.loads(obs)["executor"]=="adapter",
                               "problem":problem})
            all_costs[arm].extend(stages)
            outcome_rows = {x[0]:x[1:] for x in db.execute("SELECT pos,status,detail,grade_elapsed FROM outcomes "
                                                          "WHERE project=? AND arm=?",(project,arm))}
            prior_block = None
            for pos in act_positions:
                event_id = events[pos-1]["id"]
                charged = [r for r in stages if r["charge"]==pos]
                problem_stage = next((r for r in charged if r["status"]!="ok"),None)
                if pos in outcome_rows:
                    status, detail, grade_secs = outcome_rows[pos]
                elif problem_stage:
                    status = "unresolved" if problem_stage["status"]=="in_flight" else "adapter_error"
                    detail = f'{problem_stage["phase"]} at event {problem_stage["pos"]}'
                    if problem_stage["problem"]:
                        detail += ": " + problem_stage["problem"]
                    grade_secs = None
                elif prior_block:
                    status, detail, grade_secs = "blocked", prior_block, None
                else:
                    status, detail, grade_secs = "pending", None, None
                if status in ("unresolved","adapter_error","grader_error") and prior_block is None:
                    prior_block = f"{event_id} ({status})"
                by_task[(project,event_id)][arm]=status
                stats[arm][status]+=1
                details.append({"scenario":project,"arm":arm,"event":event_id,"position":pos,"status":status,
                                "detail":detail,"grade_seconds":grade_secs,"cost":costs(charged),
                                "cumulative_cost":costs([r for r in stages if r["charge"]<=pos])})
    arm_totals = {}
    for arm in arms:
        counts = stats[arm]
        arm_totals[arm] = score_counts(counts)
        arm_totals[arm]["cost"] = costs(all_costs[arm])
    primary = {key: row for key, row in by_task.items() if key != ("feedback", "before")}
    primary_arms = {arm: score_counts(Counter(row[arm] for row in primary.values())) for arm in arms}
    return {
        "protocol": PROTOCOL,
        "arms": arm_totals,
        "paired": compare(by_task, arms),
        "primary": {
            "excludes": ["feedback/before"],
            "arms": primary_arms,
            "paired": compare(primary, arms),
        },
        "all_arms_rankable": all(s["rankable"] for s in arm_totals.values()),
        "actions": details,
    }


def score_counts(counts):
    assigned = sum(counts.values())
    graded = counts["pass"] + counts["wrong"]
    return {
        "assigned": assigned, "graded": graded, "rankable": bool(assigned) and graded == assigned,
        "counts": dict(counts), "pass_per_assigned": counts["pass"] / assigned if assigned else None,
        "pass_rate_graded": counts["pass"] / graded if graded else None,
    }


def compare(by_task, arms):
    paired = {}
    for n, left in enumerate(arms):
        for right in arms[n + 1:]:
            counts = Counter()
            for row in by_task.values():
                a, b = row[left], row[right]
                if a not in ("pass", "wrong") or b not in ("pass", "wrong"):
                    outcome = "unpaired"
                elif a == b:
                    outcome = "both_" + a
                else:
                    outcome = "left_only_pass" if a == "pass" else "right_only_pass"
                counts[outcome] += 1
            paired[f"{left}_vs_{right}"] = dict(counts)
    return paired


def execute(args, modules=None):
    names = SCENARIOS if args.scenario=="all" else (args.scenario,)
    if modules is None:
        modules={name:importlib.import_module("episodes."+name) for name in names}
    if args.through and len(names) != 1:
        raise ValueError("--through requires exactly one scenario")
    if len(args.arms)!=len(set(args.arms)):
        raise ValueError("duplicate arm")
    if any(k not in os.environ for k in args.pass_env):
        raise ValueError("requested environment variable unavailable")
    argv, files = v1.command_identity(json.loads(args.adapter_json))
    projects={}
    hashes={}
    for name in names:
        module=modules[name]
        events=module.build(args.split)
        validate(events)
        all_events_hash = hashlib.sha256(v1.dump(events).encode()).hexdigest()
        if args.through:
            stops = [i for i, e in enumerate(events, 1) if e["kind"] == "act" and e["id"] == args.through]
            if not stops:
                raise ValueError("unknown action for --through")
            events = events[:stops[0]]
        projects[name]=(module,events)
        extra = getattr(module, "fingerprint_files", lambda split: [])(args.split)
        hashes[name]={"module":v1.digest(Path(module.__file__)), "events":all_events_hash,
                      "extra_sha256":[v1.digest(Path(p)) for p in extra]}
    cfg={"protocol":PROTOCOL,"split":args.split,"through":args.through,"arms":args.arms,"project_order":list(names),"scenarios":hashes,
         "runner":v1.digest(Path(__file__)),"stages":v1.digest(Path(v1.__file__)),"adapter":args.adapter_id,
         "argv":argv,"adapter_files":files,"pass_env_names":sorted(args.pass_env)}
    out=args.out.resolve()
    out.mkdir(exist_ok=True,parents=True)
    with (out/"run.lock").open("a") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("another trajectory process owns this output") from exc
        with contextlib.closing(sqlite3.connect(out/"ledger.sqlite3")) as db:
            db.executescript(v1.SCHEMA+SCHEMA)
            stored=db.execute("SELECT body FROM config WHERE id=1").fetchone()
            if stored and stored[0]!=v1.dump(cfg):
                raise ValueError("trajectory, adapter or input changed; use another output directory")
            with db:
                db.execute("INSERT OR IGNORE INTO config VALUES(1,?)",(v1.dump(cfg),))
            def publish():
                report=collect(db,projects,args.arms)
                report.update(split=args.split,adapter_id=args.adapter_id,through=args.through)
                for name in ("feedback", "travel"):
                    if name not in projects or not hasattr(projects[name][0], "diagnose"):
                        continue
                    source, events = projects[name]
                    actions = [e["id"] for e in events if e["kind"] == "act"]
                    diagnostics = {}
                    for arm in args.arms:
                        rows = db.execute(
                            "SELECT event_id,answer FROM outcomes WHERE project=? AND arm=? "
                            "AND status IN ('pass','wrong')", (name, arm))
                        submissions = {event_id: json.loads(answer) for event_id, answer in rows}
                        status = "prefix" if args.through else "complete" if len(submissions) == len(actions) else "incomplete"
                        info = {"status": status, "submitted": len(submissions)}
                        if name == "feedback" or status == "complete":
                            info["values"] = source.diagnose(submissions, args.split)
                        if name == "feedback":
                            rows = {a["event"]: a["status"] for a in report["actions"]
                                    if a["scenario"] == name and a["arm"] == arm}
                            info["initial_status"] = rows[actions[0]]
                            info["post_feedback"] = {
                                "assigned": len(actions) - 1,
                                "passed": sum(rows[event_id] == "pass" for event_id in actions[1:]),
                                "graded": sum(rows[event_id] in ("pass", "wrong") for event_id in actions[1:]),
                            }
                        diagnostics[arm] = info
                    report[name + "_diagnostics"] = diagnostics
                temp=out/"summary.json.tmp"
                temp.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
                os.replace(temp,out/"summary.json")
                return report
            try:
                for name,(module,events) in projects.items():
                    trajectory(db,name,module,events,args,argv)
                    publish()
            finally:
                report=publish()
        if report["all_arms_rankable"]:
            # The database is closed, and this process still holds the exclusive run lock.
            checksum = v1.digest(out / "ledger.sqlite3")
            temporary_hash = out / "ledger.sqlite3.sha256.tmp"
            temporary_hash.write_text(checksum + "\n", encoding="ascii")
            os.replace(temporary_hash, out / "ledger.sqlite3.sha256")
    return report


def parse(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--scenario",choices=(*SCENARIOS,"all"),default="all")
    p.add_argument("--split",choices=SPLITS,default="dev")
    p.add_argument("--through", metavar="ACT_ID", help="stop after this action in a single scenario; use a fresh run directory")
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--adapter-id",required=True)
    p.add_argument("--adapter-json",required=True)
    p.add_argument("--arms",nargs="+",choices=v1.ARMS,default=list(v1.ARMS))
    p.add_argument("--pass-env",action="append",default=[],metavar="NAME")
    return p.parse_args(argv)


def main():
    try:
        report=execute(parse())
    except (OSError,ValueError,sqlite3.Error) as exc:
        print(str(exc),file=sys.stderr)
        return 2
    print(json.dumps({k:v["counts"] for k,v in report["arms"].items()}))
    return int(not report["all_arms_rankable"])


if __name__=="__main__":
    raise SystemExit(main())
