"""Custodian entry point. Verify a private, already-frozen v2.1 form before running either arm."""
import argparse
from collections import Counter
import importlib
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import run_wave as wave

R07 = "e4eeff0d5bd6c5a2da56404695450f593eb0401a"
BASE = "2e1d81ca287c3c4c410095f73bc89f7da8fb20a3"


def pinned(path, commit, name):
    content = subprocess.check_output(["git", "-C", str(ROOT), "show", commit + ":" + name])
    if path.read_bytes() != content:
        raise ValueError("Frozen implementation mismatch: " + name)


def preflight(form, expected_hash):
    if hashlib.sha256((form.parent / "freeze.json").read_bytes()).hexdigest() != expected_hash:
        raise ValueError("Evaluator manifest differs from the commitment")
    _, manifest, _ = wave.validation(form, "confirmation")
    old = {fp["events"] for f in (ROOT / "validation").glob("r*/freeze.json")
           for fp in json.loads(f.read_bytes())["scenarios"].values()}
    scenarios = manifest["scenarios"]
    if set(scenarios) != set(wave.SCENARIOS) or any(v["events"] in old for v in scenarios.values()):
        raise ValueError("Expected three fresh project trajectories; existing validation events are ineligible")
    if manifest["primary"] != 12 or manifest["deliverables"] != 13:
        raise ValueError("Expected the preregistered 12 primary and 13 total submissions")
    with wave.eval_imports(form):
        for name, fingerprint in scenarios.items():
            module = importlib.import_module("episodes." + name)
            events = module.build("confirmation")
            digest = hashlib.sha256(importlib.import_module("run_eval").dump(events).encode()).hexdigest()
            if digest != fingerprint["events"]:
                raise ValueError("Actual evaluator events differ from the commitment")
    pinned(wave.HOST / "release/wiki-memory/wiki.py", BASE, "frozen-base/wiki-memory/wiki.py")
    pinned(wave.DEFAULT_ADAPTER, BASE, "historical-harness/codex_adapter.py")
    candidate = ROOT / "candidates/first_wiki"
    for name in ("first.py", "adapter.py", "dependencies.sha256"):
        pinned(candidate / name, R07, "candidates/first_wiki/" + name)
    subprocess.run(["sha256sum", "--check", "--status", "dependencies.sha256"], check=True, cwd=candidate)
    return candidate / "adapter.py"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("form", type=Path, help="private form's eval/ directory")
    parser.add_argument("manifest_sha256")
    parser.add_argument("--out", type=Path, help="run the paired comparison in this directory; omit for preflight")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    form = args.form.resolve()
    candidate = preflight(form, args.manifest_sha256)
    if args.out is None:
        print("Preflight passed")
        return
    args.out.mkdir(parents=True, exist_ok=args.resume)
    reports = []
    for arm, adapter in (("original", wave.DEFAULT_ADAPTER), ("r07", candidate)):
        dest = args.out / arm
        cmd = [str(wave.study.PYTHON), "-B", str(ROOT / "research/cache_luna_prior.py"), "wave", "run",
               "--eval-root", str(form), "--scenario", "all", "--out", str(dest), "--adapter", str(adapter)]
        if args.resume and dest.exists():
            cmd.append("--resume")
        # Only the custodian sees checkpoints and outcomes until both arms seal.
        with (args.out / (arm + ".log")).open("ab") as log:
            subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, check=True)
        result = json.loads((dest / "effective-summary.json").read_bytes())
        if (result["status"] != "complete" or result["model"] != "gpt-6-luna" or
                result["evaluation_manifest_sha256"] != args.manifest_sha256 or
                result["primary"]["assigned"] != 12 or result["all"]["assigned"] != 13 or
                result["reused_cost"]["requests"]):
            raise ValueError("Incomplete or mismatched paired evidence")
        reports.append(result)
    totals = [r["cost"]["input_tokens"] + r["cost"]["output_tokens"] for r in reports]
    projects = {}
    for name in wave.SCENARIOS:
        before, after = [r["projects"][name] for r in reports]
        if before["fingerprint"] != after["fingerprint"]:
            raise ValueError("Different project inputs")
        def grades(project):
            return {a["event"]: a["grade"] for a in project["actions"]}
        original, r07 = grades(before), grades(after)
        if original.keys() != r07.keys():
            raise ValueError("Unpaired actions")
        projects[name] = dict(Counter(f"{grade}->{r07[event]}" for event, grade in original.items()))
    print(json.dumps({"manifest": args.manifest_sha256, "arms": ["original", "r07"],
                      "primary": [r["primary"] for r in reports], "all": [r["all"] for r in reports],
                      "per_project_all_actions": projects, "tokens": totals, "token_ratio": totals[1] / totals[0],
                      "accuracy_gate": reports[1]["primary"]["pass"] == 12,
                      "token_gate": totals[1] * 10 < totals[0] * 3}, indent=2))


if __name__ == "__main__":
    main()
