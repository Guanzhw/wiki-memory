"""Independent eval root for a governed Codex wave and strictly matched historical references."""
import argparse
from collections import Counter, defaultdict
import contextlib
import functools
import hashlib
import io
import os
import json
from pathlib import Path
import sqlite3
import sys
import zipfile

HERE=Path(__file__).resolve().parent
# The receipts bind the study source and executable by identity. Use the restored
# external runtime when available; otherwise use tracked sources for offline work.
configured_workspace = os.environ.get("WIKI_EVAL_RUNTIME")
RUNTIME = Path(configured_workspace).resolve() if configured_workspace else HERE.parent
if not configured_workspace and not (RUNTIME/"wiki-auto-research/study.py").is_file():
    RUNTIME = None
STUDY_DIR = RUNTIME/"wiki-auto-research" if RUNTIME else HERE/"history/001"
sys.path.insert(0, str(STUDY_DIR))
import study

HOST = study.FAST if RUNTIME else HERE/"historical-harness"
OLD_EVAL = study.EVAL if RUNTIME else HERE/"frozen-base/wiki-memory/eval"
if not RUNTIME:
    sys.path.insert(0, str(HOST))
OLD_REFERENCE=STUDY_DIR/"runs/001-source-wiki/confirmation-baseline"
HOST_FILES=[HOST/n for n in ("codex_adapter.py","codex_tools.py","codex_surface.py","governed_proxy.py","budget.py",
                            "calibrated-holds.json","release/wiki-memory/wiki.py")]
HOST_FILES += [Path("/opt/codex/bin/codex"),study.PYTHON,Path(study.__file__)]
FROZEN_RUNNER={"runner":"episodes/run.py","stages":"run_eval.py","parallel":"episodes/parallel.py"}
SCENARIOS=("continuous","feedback","travel")
DEFAULT_ADAPTER=HOST/"codex_adapter.py"


def unique_read(path):
    def pairs(entries):
        d={}
        for k,v in entries:
            if k in d: raise ValueError("duplicate key in frozen manifest")
            d[k]=v
        return d
    return json.loads(path.read_bytes(),object_pairs_hook=pairs)


def validation(root,split):
    """Read only the signed-off manifest and byte hashes; no task text goes into the report."""
    root=root.resolve(strict=True)
    manifest=root.parent/"freeze.json"
    m=unique_read(manifest)
    if m.get("split")!=split or not isinstance(m.get("files"),dict):
        raise ValueError("validation root is not frozen for this split")
    for directory,entries in ((root,m["files"]), (root.parent,m.get("extra_files",{}))):
        if not isinstance(entries,dict):
            raise ValueError("expected a mapping of frozen files to hashes")
        for rel,want in entries.items():
            name=Path(rel)
            src=directory/name
            if name.is_absolute() or ".." in name.parts or src.resolve()!=src or study.digest(src)!=want:
                raise ValueError(f"validation dependency checksum mismatch: {rel}")
    for k,rel in FROZEN_RUNNER.items():
        expected=study.digest(OLD_EVAL/rel)
        if m.get(k)!=expected or m["files"].get(rel)!=expected:
            raise ValueError("only the original execution and scoring runner are admitted: "+rel)
    for dep in ("episodes/readback.py","replay.py","episodes/__init__.py"):
        if m["files"].get(dep)!=study.digest(OLD_EVAL/dep):
            raise ValueError("runner dependency differs from frozen v2.1: "+dep)
    for name,fp in m["scenarios"].items():
        if fp["module"]!=m["files"].get("episodes/"+name+".py"):
            raise ValueError("scenario module fingerprint is not backed by the source manifest")
    return root,m,study.digest(manifest)


@contextlib.contextmanager
def eval_imports(root):
    # study imports scenario modules lazily. Switching this isolated process must also
    # evict the old Python import cache; no files or globals in the original source change.
    original_path=sys.path.copy()
    def affected(n): return n in ("run_eval","replay") or n=="episodes" or n.startswith("episodes.")
    originals={k:v for k,v in sys.modules.items() if affected(k)}
    for k in originals:del sys.modules[k]
    previous=study.EVAL
    study.EVAL=root
    sys.path.insert(0,str(root))
    try:
        from episodes import parallel
        if Path(parallel.__file__).resolve() !=root/"episodes/parallel.py" or Path(parallel.v1.__file__).resolve()!=root/"run_eval.py":
            raise ValueError("Python did not load the frozen validation runner")
        yield
    finally:
        study.EVAL=previous
        for key in list(sys.modules):
            if affected(key):del sys.modules[key]
        sys.modules.update(originals)
        sys.path[:]=original_path


def run_wave(args,offline=None):
    root,m,pin=validation(args.eval_root,args.split)
    if args.adapter.resolve()!=DEFAULT_ADAPTER and "--evidence-dir" not in args.adapter_arg:
        args.adapter_arg += ["--evidence-dir",str(args.out.resolve()/"stage-evidence")]
    if args.adapter.resolve()!=DEFAULT_ADAPTER and args.adapter.parent.name=="feedback_wiki":
        args.dependency += [STUDY_DIR/"candidates/source_wiki/adapter.py",
                            STUDY_DIR/"candidates/source_wiki/source_wiki.py"]
    args.dependency += [Path(__file__).resolve(),root.parent/"freeze.json"]
    original_plan=study.plan
    def guarded_plan(parsed,out):
        cfg=original_plan(parsed,out)
        if cfg["scenario_fingerprints"]!={n:m["scenarios"][n] for n in cfg["run_project_order"]}:
            raise ValueError("generated event/module/extra-data fingerprint differs from frozen validation manifest")
        cfg.update(eval_root=str(root),eval_manifest_sha256=pin)
        return cfg
    with eval_imports(root):
        try:
            study.plan=guarded_plan
            result=study.execute(args,offline)
        finally:
            study.plan=original_plan
    return result


def zip_files(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {p.filename:hashlib.sha256(z.read(p)).hexdigest() for p in z.infolist() if not p.is_dir()}


def sum_cost(rows):
    keys=("requests","input_tokens","output_tokens","upper_nanodollars","active_seconds","local_archives","model_sessions")
    return {k:sum(r[k] for r in rows) for k in keys}


def inspect_wave(wave,split,original_only,expected_mode="original-prepaid-api"):
    """Join each charged call to an exact shard stage; reject missing or ambiguous joins."""
    cfg=study.read(wave/"freeze.json");timing=study.read(wave/"timing.json")
    if cfg["split"]!=split or cfg["model"]!=study.MODEL or cfg["transport"]!=expected_mode or timing["status"]!="complete":
        raise ValueError("incomplete wave, wrong split, or wrong provider provenance")
    if original_only and Path(cfg["candidate"]).resolve()!=DEFAULT_ADAPTER:
        raise ValueError("reference reuse requires original wiki host")
    for path in HOST_FILES:
        if cfg["files"].get(str(path))!=study.digest(path):
            raise ValueError(f"host code identity differs from the frozen donor: {path.name}")
    # The original checker verifies every paid stage against the receipt, native Codex
    # proof, and global prepaid ledger. It separately verifies local archive evidence.
    if study.summarize(wave,cfg,timing["wall_seconds"])!=timing:
        raise ValueError("wave summary or stage receipts do not reconcile")
    shard=wave/split
    bind=study.read(shard/"parallel-config.json")
    protocol=bind["canonical_config"]
    if (bind["wrapper_sha256"]!=cfg["runner_sha256"] or protocol["scenarios"]!=cfg["scenario_fingerprints"] or
            protocol["runner"]!=cfg["grader_sha256"] or protocol["stages"]!=cfg["stages_sha256"]):
        raise ValueError("sealed runner and study fingerprints disagree")
    with study.db_at(wave/"receipts.sqlite3",True) as db:
        invocations={r["id"]:dict(r) for r in db.execute("SELECT * FROM invocations WHERE arm='wiki'")}
        calls=defaultdict(list)
        for r in db.execute("SELECT r.invocation,p.* FROM proxy_calls p JOIN routing r ON r.stage=p.stage "
                            "WHERE p.arm='wiki' ORDER BY p.started,p.call_id"):
            calls[r["invocation"]].append(dict(r))
    unused=set(invocations)
    ledger=shard/"ledger.sqlite3"
    if study.digest(ledger)!=(shard/"ledger.sqlite3.sha256").read_text().strip():
        raise ValueError("wave ledger is not sealed")
    with study.db_at(ledger,True) as db:
        stages=db.execute("SELECT * FROM stages WHERE arm='wiki' ORDER BY task,ordinal,phase DESC").fetchall()
        outcomes=[dict(r) for r in db.execute("SELECT project,pos,event_id,status FROM outcomes WHERE arm='wiki' ORDER BY project,pos")]
    projects={}
    for project in cfg["run_project_order"]:
        targets=[r for r in outcomes if r["project"]==project]
        if not targets or any(r["status"] not in ("pass","wrong") for r in targets):
            raise ValueError("reference requires complete scored deliveries")
        actions={r["pos"]:{"event":r["event_id"],"position":r["pos"],"grade":r["status"],"stages":[]} for r in targets}
        for st in (x for x in stages if x["task"]==project):
            if st["status"]!="ok" or not st["snapshot"]:
                raise ValueError("unverified stage")
            phase=st["phase"];pos=st["ordinal"]
            key=hashlib.sha256(st["request"].encode()).hexdigest()
            files=zip_files(st["snapshot"])
            # The stage executes inside the runner's measured interval. The exact
            # artifact manifest disambiguates overlapping scenario/arm stage windows.
            matches=[]
            for ident in unused:
                inv=invocations[ident]
                if (inv["phase"]!=phase or inv["packet_sha"]!=key or inv["entered"]<st["started"]
                        or inv["entered"]>st["started"]+st["elapsed"] or inv["status"]!="ok"):
                    continue
                if phase=="solve":
                    observed={p:h for p,h in files.items() if p!="answer.json"}
                    wanted=json.loads(inv["work_before"])
                else:
                    observed=files;wanted=json.loads(inv["memory_after"])
                if wanted==observed:matches.append(ident)
            if len(matches)!=1:
                raise ValueError(f"ambiguous receipt-to-checkpoint join: {project}/{phase}/{pos}")
            ident=matches[0];unused.remove(ident); rows=calls[ident]
            step_cost={"requests":len(rows),"input_tokens":sum(r["input_tokens"] for r in rows),
                       "output_tokens":sum(r["output_tokens"] for r in rows),
                       "upper_nanodollars":sum(r["upper_nanodollars"] for r in rows),
                       "active_seconds":st["elapsed"],"model_sessions":int(bool(rows)),
                       "local_archives":int(phase=="ingest" and not rows)}
            receipts=[{k:r[k] for k in ("call_id","response_id","actual_model","input_tokens","output_tokens","cached_tokens","reasoning_tokens","upper_nanodollars")} for r in rows]
            if phase=="solve" and not rows:
                raise ValueError("solve has no verified provider receipts")
            charge=pos if phase=="solve" else next(n for n in actions if n>pos)
            actions[charge]["stages"].append({"position":pos,"phase":phase,"invocation":ident,"receipts":receipts,"cost":step_cost})
        for act in actions.values():act["cost"]=sum_cost([s["cost"] for s in act["stages"]])
        projects[project]={"fingerprint":cfg["scenario_fingerprints"][project],"origin":str(wave),
                           "adapter":cfg["candidate"],"adapter_sha256":cfg["files"][cfg["candidate"]],"host":cfg["host"],
                           "actions":list(actions.values()),"cost":sum_cost([r["cost"] for r in actions.values()]),
                           "score":dict(Counter(r["grade"] for r in actions.values()))}
    if unused:raise ValueError("orphan stage costs")
    return {"projects":projects,"ledger_sha256":study.digest(ledger),"config":cfg,"split":split}


def effective(projects,root,m,pin,kind,split):
    """Apply the frozen same-trajectory grader after original artifacts and all receipts were sealed."""
    from copy import deepcopy
    projects=deepcopy(projects)
    for name,project in projects.items():
        for a in project["actions"]:
            a["provisional_grade"]=a["grade"]
        if name=="feedback" and split=="confirmation":
            with eval_imports(root):
                from episodes import feedback
                grader=getattr(feedback,"grade_with_history",None)
                if not callable(grader):
                    raise ValueError("this validation needs the pinned, history-aware diagnosis grader")
                with study.db_at(Path(project["origin"])/split/"ledger.sqlite3",True) as db:
                    rows=db.execute("SELECT pos,event_id,status,answer FROM outcomes WHERE arm='wiki' AND project='feedback' ORDER BY pos").fetchall()
                    saved=db.execute("SELECT p.body FROM public_posts p JOIN outcomes o ON p.project=o.project AND p.arm=o.arm AND p.pos=o.pos "
                                     "WHERE p.project='feedback' AND p.arm='wiki' AND o.event_id='before'").fetchall()
                if len(rows)!=4 or any(r["status"] not in ("pass","wrong") or r["answer"] is None for r in rows):
                    raise ValueError("diagnosis requires the four original valid same-arm submissions")
                submitted={r["event_id"]:json.loads(r["answer"]) for r in rows}
                if len(saved)!=1 or "before" not in submitted:
                    raise ValueError("missing unique same-trial public feedback")
                posted=json.loads(saved[0]["body"])
                if (posted.get("own_submission")!=submitted["before"] or not posted.get("observed_feedback")
                        or posted["observed_feedback"]!=feedback.feedback("before",submitted["before"],split)):
                    raise ValueError("first-order receipt differs from the actual same-arm public post")
                diagnosis=[a for a in project["actions"] if a["event"]=="diagnose"]
                if len(diagnosis)!=1 or len(submitted)!=4 or "diagnose" not in submitted:
                    raise ValueError("ambiguous diagnosis trajectory")
                ok,detail=grader("diagnose",submitted["diagnose"],split,submitted)
                if type(ok) is not bool or not isinstance(detail,str):
                    raise ValueError("unexpected history-aware grader result")
                diagnosis[0]["grade"]="pass" if ok else "wrong"
                diagnosis[0]["grade_source"]="sealed same-arm history-aware checker"
                diagnosis[0]["receipt_source"]="verified sealed public_posts"
        project["score"]=dict(Counter(a["grade"] for a in project["actions"]))
    def counts(actions):
        return {"assigned":len(actions),"pass":sum(a["grade"]=="pass" for a in actions),
                "wrong":sum(a["grade"]=="wrong" for a in actions)}
    acts=[a for p in projects.values() for a in p["actions"]]
    main=[a for name,p in projects.items() for a in p["actions"] if (name,a["event"])!=("feedback","before")]
    receipts=[c["response_id"] for a in acts for s in a["stages"] for c in s["receipts"]]
    if len(set(receipts))!=len(receipts):
        raise ValueError("a physical receipt is charged to two actions")
    return {"schema":1,"status":"complete","kind":kind,"arm":"wiki","split":split,"model":study.MODEL,
            "evaluation_manifest_sha256":pin,"evaluation_version":m.get("version"),"projects":projects,
            "primary":counts(main),"all":counts(acts),"cost":sum_cost([p["cost"] for p in projects.values()]),
            "new_cost":sum_cost([p["cost"] for p in projects.values() if p["origin_kind"]=="fresh"]),
            "reused_cost":sum_cost([p["cost"] for p in projects.values() if p["origin_kind"]=="reused"])}


def borrowed_inputs(old_project,new_project,manifest,selected):
    for field in ("events","module","extra_sha256"):
        if old_project.get(field)!=new_project.get(field):
            raise ValueError("historical scenario dependency differs: "+selected+"/"+field)
    # Continuous verifies hashes of both cited transcripts as part of generating its events.
    # Travel's official fingerprint_files separately binds that split's trip and catalog.
    # Require the exact evaluator that defined those dependencies, including its scoring.
    if selected not in ("continuous","travel"):
        raise ValueError("only the two unchanged scenario families may reuse historical scores")
    deps=["episodes/"+selected+".py","episodes/run.py","episodes/readback.py","episodes/parallel.py",
          "run_eval.py","replay.py","episodes/__init__.py"]
    for name in deps:
        if manifest["files"].get(name)!=study.digest(OLD_EVAL/name):
            raise ValueError("shared evaluator or task code differs: "+name)
    if selected=="continuous":
        for leaf in ("p01.jsonl","p02.jsonl"):
            n="vendor/agent-memory-bench/corpus/sessions/xs-join-batch/"+leaf
            if manifest["files"].get(n)!=study.digest(OLD_EVAL/n):
                raise ValueError("continuous source history differs: "+leaf)


def require_runtime():
    if not RUNTIME:
        raise ValueError("historical inference/replay needs the separate runtime bundle; "
                         "set WIKI_EVAL_RUNTIME to its workspace root (see RUN_WAVE.md). "
                         "Use verify for the public offline check.")


def publish_run(args,offline=None):
    require_runtime()
    root,m,pin=validation(args.eval_root,args.split)
    result=run_wave(args,offline)
    if result["status"]!="complete":
        return result
    wave=args.out.resolve()
    audited=inspect_wave(wave,args.split,False,"offline-fixture" if offline is not None else "original-prepaid-api")
    for project in audited["projects"].values():
        project.update(origin_kind="fresh",ledger_sha256=audited["ledger_sha256"])
    doc=effective(audited["projects"],root,m,pin,"fresh-wave",args.split)
    study.save(wave/"action-receipts.json",doc["projects"])
    doc["transport"]=audited["config"]["transport"]
    study.save(wave/"effective-summary.json",doc)
    return doc


def reference(args,offline=False):
    require_runtime()
    root,m,pin=validation(args.eval_root,args.split)
    mode="offline-fixture" if offline else "original-prepaid-api"
    selected=args.fresh_wave.resolve()
    donor=args.reuse_from.resolve()
    if donor==selected:raise ValueError("fresh wave and historical donor must be distinct")
    new=inspect_wave(selected,args.split,True,mode)
    old=inspect_wave(donor,args.split,True,mode)
    if new["config"].get("eval_manifest_sha256")!=pin or new["config"]["arms"]!=["wiki"] or set(new["projects"])!={"feedback"}:
        raise ValueError("expected the matching frozen single-trajectory Wiki baseline")
    if new["projects"]["feedback"]["fingerprint"]!=m["scenarios"]["feedback"]:
        raise ValueError("fresh feedback did not use the requested validation form")
    projects={}
    for n in SCENARIOS:
        origin=new if n=="feedback" else old
        p=origin["projects"][n]
        if n!="feedback":
            borrowed_inputs(p["fingerprint"],m["scenarios"][n],m,n)
        p.update(origin_kind="fresh" if n=="feedback" else "reused",ledger_sha256=origin["ledger_sha256"])
        projects[n]=p
    out=args.out.resolve()
    out.mkdir(parents=True,exist_ok=True)
    doc=effective(projects,root,m,pin,"composite-reference",args.split)
    doc["transport"]=mode
    for name in ("effective-summary.json","reference.json"):
        path=out/name
        if path.exists() and study.read(path)!=doc:
            raise ValueError("existing composite reference differs")
        study.save(path,doc)
    return doc


def parse(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="action",required=True)
    travel=sub.add_parser("grade-travel",help="Score public travel answers with the versioned constraint checker")
    travel.add_argument("--submissions",type=Path,required=True,help="JSON object keyed by guest-01 ... guest-05")
    travel.add_argument("--split",choices=("dev","confirmation"),required=True)
    verify=sub.add_parser("verify",help="Verify the public frozen form offline")
    verify.add_argument("--eval-root",type=Path,required=True)
    verify.add_argument("--split",choices=("dev","confirmation"),default="confirmation")
    process=sub.add_parser("run")
    compose=sub.add_parser("reference")
    for group in (process,compose):
        group.add_argument("--eval-root",type=Path,required=True)
        group.add_argument("--out",type=Path,required=True)
        group.add_argument("--split",choices=("dev","confirmation"),default="confirmation")
    process.add_argument("--scenario",choices=(*SCENARIOS,"all"),default="all")
    process.add_argument("--adapter",type=Path,default=DEFAULT_ADAPTER)
    process.add_argument("--baseline",type=Path,default=study.OLD,help="dev host provenance; this donor never seeds a run")
    process.add_argument("--adapter-id");process.add_argument("--baseline-host-id")
    process.add_argument("--adapter-arg",action="append",default=[])
    process.add_argument("--dependency",type=Path,action="append",default=[])
    process.add_argument("--jobs",type=int,choices=range(1,10),default=3)
    process.add_argument("--arms",nargs="+",choices=("wiki",),default=["wiki"])
    process.add_argument("--resume",action="store_true")
    compose.add_argument("--fresh-wave",type=Path,required=True)
    compose.add_argument("--reuse-from",type=Path,default=OLD_REFERENCE)
    return p.parse_args(argv)


if __name__=="__main__":
    try:
        args=parse()
        if args.action=="grade-travel":
            from research.travel_constraints import score
            submissions=unique_read(args.submissions)
            if not isinstance(submissions,dict):
                raise ValueError("expected an object of actual guest submissions")
            print(json.dumps(score(submissions,args.split),indent=2))
            raise SystemExit(0)
        if args.action=="verify":
            _,manifest,pin=validation(args.eval_root,args.split)
            print(json.dumps({"version":manifest.get("version"),"files":len(manifest["files"]),
                              "extra_files":len(manifest.get("extra_files",{})),"sha256":pin}))
            raise SystemExit(0)
        result=publish_run(args) if args.action=="run" else reference(args)
        # The launch console publishes aggregate progress. Prompts, answers and private test
        # values are never printed here; sealed local evidence remains available for audits.
        print(json.dumps({k:result[k] for k in ("status","kind","primary","all","cost") if k in result}))
        raise SystemExit(0 if result["status"]=="complete" else 1)
    except (OSError,ValueError,sqlite3.Error,RuntimeError,KeyError) as e:
        print("wave stopped: "+str(e),file=sys.stderr)
        raise SystemExit(2)
