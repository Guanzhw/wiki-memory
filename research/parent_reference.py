"""Build and independently re-audit the source-wiki parent on a new validation form."""
import argparse
from pathlib import Path
import sqlite3
import sys

import judge
from judge import require, wave

PREVIOUS = wave.HERE.parent / "wiki-auto-research"
SOURCE = PREVIOUS / "candidates/source_wiki"
DONOR = PREVIOUS / "runs/001-source-wiki/confirmation-candidate"
DONOR_LEDGER = "321d7674c082ab1e5b69e82b60ec1d3731d167b760f5e99b08f1b69ab072005b"
# From Git commit 8e38c0322f82bc715fcc153cfc95ef9a2472a6f7 (history/source-wiki).
FROZEN_CODE = {"adapter.py": "d250ede2cd0966314c828dae56323fe6c82b00cbcb97f148f99577920364cde2",
               "source_wiki.py": "b01fedc217f429d712057aaaef6ce32ae75e5465ef997ce96c822e76733aa48f"}
SPLIT = "confirmation"


def same_parent(audit, origin):
    cfg = audit["config"]
    require(cfg["candidate"] == str(SOURCE / "adapter.py") and cfg["arms"] == ["wiki"]
            and cfg["model"] == judge.MODEL and cfg["transport"] == "original-prepaid-api"
            and cfg["split"] == SPLIT, "wrong source-wiki candidate, model, split, arm or transport")
    require(cfg["adapter_args"] == ["--evidence-dir", str(origin / "stage-evidence")],
            "source-wiki invocation does not match the historical entrypoint")
    declared = {Path(path).name: sha for path, sha in cfg["files"].items()
                if Path(path).parent == SOURCE and Path(path).suffix == ".py"}
    require(declared == FROZEN_CODE, "frozen candidate file list or hashes differ")
    present = {p.name: wave.study.digest(p) for p in SOURCE.glob("*.py") if not p.name.startswith("test")}
    require(present == FROZEN_CODE, "installed candidate differs from historical code")


def build(fresh):
    fresh = fresh.resolve(strict=True)
    require(fresh != DONOR, "feedback requires a fresh run on this validation form")
    cfg = judge.read(fresh / "freeze.json")
    root, manifest, pin = wave.validation(Path(cfg["eval_root"]), SPLIT)
    old = wave.inspect_wave(DONOR, SPLIT, False)
    new = wave.inspect_wave(fresh, SPLIT, False)
    same_parent(old, DONOR)
    same_parent(new, fresh)
    require(old["ledger_sha256"] == DONOR_LEDGER and set(old["projects"]) == set(judge.FAMILIES),
            "historical parent donor seal or coverage mismatch")
    require(set(new["projects"]) == {"feedback"} and new["config"]["eval_manifest_sha256"] == pin,
            "expected the fresh feedback-only parent wave on this form")
    projects = {}
    for name in judge.FAMILIES:
        is_fresh = name == "feedback"
        audit = new if is_fresh else old
        p = audit["projects"][name]
        if is_fresh:
            require(p["fingerprint"] == manifest["scenarios"][name], "fresh feedback fingerprint differs")
        else:
            wave.borrowed_inputs(p["fingerprint"], manifest["scenarios"][name], manifest, name)
        projects[name] = dict(p, origin_kind="fresh" if is_fresh else "reused", ledger_sha256=audit["ledger_sha256"])
    result = wave.effective(projects, root, manifest, pin, "composite-parent", SPLIT)
    result["transport"] = "original-prepaid-api"
    judge.inspect(result)
    return result


def export(fresh, out):
    result = build(fresh)
    file = out / "parent.json"
    if file.is_file():
        require(judge.read(file) == result, "existing parent differs from the sealed inputs")
    else:
        out.mkdir(parents=True, exist_ok=True)
        wave.study.save(file, result)
    return result


def verified_parent(path):
    saved = judge.read(path / "parent.json" if path.is_dir() else path)
    require(saved["kind"] == "composite-parent", "expected an independently measured source-wiki parent")
    recomputed = build(Path(saved["projects"]["feedback"]["origin"]))
    require(saved == recomputed, "parent summary differs from independently audited origins")
    return recomputed


def main():
    import json
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    pack = sub.add_parser("build")
    pack.add_argument("--fresh-wave", type=Path, required=True)
    pack.add_argument("--out", type=Path, required=True)
    assess = sub.add_parser("judge")
    for name in ("parent", "candidate", "reference", "out"):
        assess.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    if args.command == "build":
        result = export(args.fresh_wave, args.out)
    else:
        result = judge.decide({"reference": judge.verified(args.reference, "reference"),
                               "candidate": judge.verified(args.candidate, "candidate"),
                               "incumbent": verified_parent(args.parent)})
        judge.write_report(args.out, result)
    print(json.dumps({k: result[k] for k in ("status", "kind", "primary", "all", "selected", "goal_met") if k in result}))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        print("unable to verify parent: " + str(exc), file=sys.stderr)
        raise SystemExit(2)
