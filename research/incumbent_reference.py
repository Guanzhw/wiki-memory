"""Compare a tagged prior candidate on a new form using one fresh feedback trajectory."""
import argparse
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import judge
from judge import require, wave

SPLIT = "confirmation"
UNCHANGED = ("continuous", "travel")
BUDGET_WRAPPER = "research/cache_reconcile.py"
BUDGET_WRAPPER_SHA = "d7486196caba09ee5d88974b8f05e72768541392b3dc6c27a86dd4486676fb7b"
BUDGET_EXTENSION = "research/cache_r04.py"
BUDGET_EXTENSION_SHA = "e8f89b95800fad7c129d93a8303319fc7794d33a19b370f584d68c894bc1ac1f"
LUNA_PRIOR_WRAPPER = "research/cache_luna_prior.py"
LUNA_PRIOR_SHA = "2eb1b01cd75d36af859fd33b0bdc08a79593b2b6f3ca90f6be6a6b5e34f1ed61"


def git(*args):
    return subprocess.check_output(["git", "-C", str(wave.HERE), *args], stderr=subprocess.DEVNULL)


def tagged_commit(tag):
    require(tag.startswith("result/") and len(tag.split("/")) == 2, "expected a result/<version> Git tag")
    ref = "refs/tags/" + tag
    git("check-ref-format", ref)
    return git("rev-parse", "--verify", ref + "^{commit}").decode().strip()


def bind_result(old, tag, commit):
    record_path = "results/" + tag.split("/")[1] + "/decision.json"
    data = git("show", commit + ":" + record_path)
    rec = json.loads(data)
    score, rows, _, _ = judge.inspect(old)
    expected = [dict(condition="candidate", **row) for row in rows.values()]
    key = lambda row: (row["project"], row["position"])
    require(rec["status"] == "complete" and rec["model"] == old["model"] and rec["split"] == old["split"]
            and rec["evaluation_manifest_sha256"] == old["evaluation_manifest_sha256"]
            and rec["conditions"]["candidate"] == score
            and sorted((row for row in rec["rows"] if row["condition"] == "candidate"), key=key) == sorted(expected,key=key),
            "prior wave grades or per-action measured costs differ from tagged result")
    return hashlib.sha256(data).hexdigest()


def dependency_map(cfg, origin, commit):
    """Only the validation manifest may change; names of the two pinned eval loaders are normalized."""
    require(cfg["split"] == SPLIT and cfg["model"] == judge.MODEL and cfg["arms"] == ["wiki"]
            and cfg["transport"] == "original-prepaid-api", "wrong model, arm, validation split or transport")
    adapter = Path(cfg["candidate"])
    require(adapter.is_absolute() and adapter == adapter.resolve() and adapter.is_relative_to(wave.HERE)
            and str(adapter) in cfg["files"], "candidate entry point must be the same Git-tracked source")
    args = list(cfg["adapter_args"])
    # Only the run-specific output folder differs; preserve every other argument including its order.
    require(args.count("--evidence-dir") == 1, "missing or ambiguous per-run evidence directory")
    i = args.index("--evidence-dir") + 1
    require(i < len(args) and args[i] == str(origin/"stage-evidence"), "candidate evidence goes to another run")
    args[i] = "<wave>/stage-evidence"
    eval_root = Path(cfg["eval_root"]).resolve()
    allowed_host = set(wave.HOST_FILES)
    hashes = {}
    budget_wrapper = None
    for name, h in cfg["files"].items():
        p = Path(name)
        if p == wave.HERE / BUDGET_WRAPPER:
            require(h == BUDGET_WRAPPER_SHA == wave.study.digest(p), "budget-only wrapper differs from its pinned version")
            budget_wrapper = h
            continue
        if p == wave.HERE / BUDGET_EXTENSION:
            require(str(wave.HERE / BUDGET_WRAPPER) in cfg["files"],
                    "extended budget accounting requires its original pinned wrapper")
            require(p.resolve() == p and h == BUDGET_EXTENSION_SHA == wave.study.digest(p),
                    "budget extension differs from its pinned version")
            continue
        if p == wave.HERE / LUNA_PRIOR_WRAPPER:
            require(all(str(wave.HERE / dep) in cfg["files"] for dep in (BUDGET_WRAPPER, BUDGET_EXTENSION)),
                    "Luna prior accounting requires both earlier pinned wrappers")
            require(p.resolve() == p and h == LUNA_PRIOR_SHA == wave.study.digest(p),
                    "Luna prior budget wrapper differs from its pinned version")
            continue
        if p == eval_root.parent / "freeze.json":
            require(h == cfg["eval_manifest_sha256"], "validation dependency disagrees with run seal")
            continue
        if p.is_relative_to(eval_root):
            rel = p.relative_to(eval_root).as_posix()
            require(rel in ("episodes/parallel.py", "episodes/readback.py"), "unexpected validation dependency")
            name = "eval/" + rel
        elif p.is_relative_to(wave.HERE):
            require(p.resolve() == p and not p.is_relative_to(wave.HERE / "validation"),
                    "invalid path in candidate dependency set")
            rel = p.relative_to(wave.HERE).as_posix()
            expected = hashlib.sha256(git("show", commit + ":" + rel)).hexdigest()
            require(expected == h, "Git and frozen candidate dependency differ: " + rel)
        else:
            require(p in allowed_host, "dependency outside both the Git project and the audited host: " + str(p))
        require(wave.study.digest(p) == h, "installed dependency differs: " + name)
        hashes[name] = h
    for key in ("episodes/parallel.py", "episodes/readback.py"):
        require("eval/"+key in hashes, "missing evaluator loader")
    require(str(eval_root.parent/"freeze.json") in cfg["files"], "missing validation-manifest dependency")
    return {"candidate": str(adapter), "adapter_args": args, "dependencies": hashes,
            "runner_sha256": cfg["runner_sha256"], "grader_sha256": cfg["grader_sha256"], "stages_sha256": cfg["stages_sha256"]}, budget_wrapper


def build(previous, tag, fresh):
    commit = tagged_commit(tag)
    previous = judge.summary_path(previous).resolve()
    origin = previous.parent
    fresh = fresh.resolve(strict=True)
    require(origin != fresh, "a fresh same-implementation feedback run is required")
    old = judge.verified(previous, "candidate")
    result_hash = bind_result(old, tag, commit)
    old_cfg = judge.read(origin/"freeze.json")
    cfg = judge.read(fresh/"freeze.json")
    old_code, old_wrapper = dependency_map(old_cfg, origin, commit)
    new_code, new_wrapper = dependency_map(cfg, fresh, commit)
    require(not old_wrapper or new_wrapper == old_wrapper, "previous budget wrapper missing or changed")
    extension_path = str(wave.HERE / BUDGET_EXTENSION)
    old_extension = old_cfg["files"].get(extension_path)
    new_extension = cfg["files"].get(extension_path)
    require(not old_extension or new_extension == old_extension, "previous budget extension missing or changed")
    luna_path = str(wave.HERE / LUNA_PRIOR_WRAPPER)
    old_luna = old_cfg["files"].get(luna_path)
    new_luna = cfg["files"].get(luna_path)
    require(not old_luna or new_luna == old_luna, "previous Luna prior wrapper missing or changed")
    require(old_code == new_code, "candidate implementation, declared dependencies, harness or arguments changed")
    root, manifest, pin = wave.validation(Path(cfg["eval_root"]), SPLIT)
    require(pin == cfg["eval_manifest_sha256"] and pin != old["evaluation_manifest_sha256"],
            "expected a different, sealed validation form")
    new = wave.inspect_wave(fresh, SPLIT, False)
    require(set(new["projects"]) == {"feedback"} and new["config"] == cfg, "expected only a new feedback trajectory")
    new_feedback = new["projects"]["feedback"]
    require(new_feedback["fingerprint"] == manifest["scenarios"]["feedback"],
            "fresh feedback fingerprint does not match target form")
    projects = {"feedback": dict(new_feedback, origin_kind="fresh", ledger_sha256=new["ledger_sha256"])}
    for name in UNCHANGED:
        old_project = old["projects"][name]
        wave.borrowed_inputs(old_project["fingerprint"], manifest["scenarios"][name], manifest, name)
        projects[name] = dict(old_project, origin_kind="reused")
    doc = wave.effective(projects, root, manifest, pin, "tagged-incumbent", SPLIT)
    doc["transport"] = "original-prepaid-api"
    doc["prior"] = {"tag": tag, "commit": commit, "decision_sha256": result_hash,
                    "summary": str(previous), "summary_sha256": wave.study.digest(previous),
                    "previous_manifest_sha256": old["evaluation_manifest_sha256"],
                    "budget_wrapper_sha256": {"prior": old_wrapper, "current": new_wrapper},
                    "runtime_sha256": hashlib.sha256(json.dumps(old_code, sort_keys=True).encode()).hexdigest()}
    # Older sealed documents predate this extension. Preserve their exact evidence fields.
    if new_extension:
        doc["prior"]["budget_extension_sha256"] = {"prior": old_extension, "current": new_extension}
    if new_luna:
        doc["prior"]["luna_prior_wrapper_sha256"] = {"prior": old_luna, "current": new_luna}
    judge.inspect(doc)
    return doc


def incumbent_path(path):
    return path / "incumbent.json" if path.is_dir() else path


def export(previous, tag, fresh, out):
    doc = build(previous, tag, fresh)
    out.mkdir(parents=True, exist_ok=True)
    path = incumbent_path(out)
    if path.is_file():
        require(judge.read(path) == doc, "existing incumbent differs from the submitted sources")
    else:
        wave.study.save(path, doc)
    return doc


def verified_incumbent(path):
    doc = judge.read(incumbent_path(path))
    require(doc["kind"] == "tagged-incumbent", "invalid incumbent record")
    rebuilt = build(Path(doc["prior"]["summary"]), doc["prior"]["tag"], Path(doc["projects"]["feedback"]["origin"]))
    require(rebuilt == doc, "incumbent record differs from Git or physical evidence")
    return rebuilt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    compose = sub.add_parser("build")
    compose.add_argument("--previous", type=Path, required=True, help="previous candidate fresh-wave directory")
    compose.add_argument("--tag", required=True, help="result/<round>")
    compose.add_argument("--fresh-feedback", type=Path, required=True)
    compose.add_argument("--out", type=Path, required=True)
    assess = sub.add_parser("judge")
    for name in ("incumbent","candidate","reference","out"):
        assess.add_argument("--"+name, type=Path, required=True)
    args = parser.parse_args()
    if args.command == "build":
        result = export(args.previous, args.tag, args.fresh_feedback, args.out)
    else:
        result = judge.decide({"reference": judge.verified(args.reference, "reference"),
                               "candidate": judge.verified(args.candidate, "candidate"),
                               "incumbent": verified_incumbent(args.incumbent)})
        judge.write_report(args.out, result)
    print(json.dumps({k: result[k] for k in ("status","kind","selected","primary","all","goal_met") if k in result}))


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, ValueError, sqlite3.Error, subprocess.CalledProcessError) as e:
        print("unable to verify tagged incumbent: " + str(e), file=sys.stderr)
        raise SystemExit(2)
