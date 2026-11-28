"""Offline validation of the frozen CL-Bench Tablib repository sequence."""

import argparse
import hashlib
import json
import subprocess
from pathlib import Path


HERE = Path(__file__).resolve().parent
TASK = "src/tasks/codebase_adaptation"
DATA = "data/codebase_adaptation/final-dataset.jsonl"
UPSTREAM_FILES = (
    DATA,
    f"{TASK}/README.md",
    f"{TASK}/variants/tablib.json",
    f"{TASK}/schedules/default.json",
    f"{TASK}/prompts.py",
    f"{TASK}/task_loader.py",
    f"{TASK}/task.py",
    f"{TASK}/generic_runtime.py",
    f"{TASK}/evaluator.py",
    "src/tasks/schedules.py",
    "src/cli.py",
    "pyproject.toml",
    "uv.lock",
)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def json_digest(value):
    wire = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha(wire.encode("utf-8"))


def snapshot(root):
    variant = json.loads((root / f"{TASK}/variants/tablib.json").read_bytes())
    default = json.loads((root / f"{TASK}/schedules/default.json").read_bytes())
    local = json.loads((HERE / "wiki_tablib_holdout.json").read_bytes())
    ids = variant["config"]["instance_ids"]
    official_stage, = [s for s in default["stages"] if s["variant"] == "tablib"]
    if local["stages"] != [official_stage] or ids != official_stage["schedule"]["instance_ids"]:
        raise ValueError("Local schedule differs from the official tablib block")

    rows = [json.loads(line) for line in (root / DATA).read_bytes().splitlines() if line]
    selected = [r for r in rows if r["repo"] == "jazzband/tablib"]
    by_id = {r["instance_id"]: r for r in selected}
    if len(ids) != len(selected) or len(set(ids)) != len(ids) or set(ids) != set(by_id):
        raise ValueError("Selection must cover the whole repository exactly once")

    entries = []
    for instance_id in ids:
        row = by_id[instance_id]
        entries.append({
            "instance_id": instance_id,
            "pr": row["pull_number"],
            "base_commit": row["base_commit"],
            "image_tag": row["image_name"],
            "problem_utf8_sha256": sha(row["problem_statement"].encode("utf-8")),
            "reference_patch_utf8_sha256": sha(row["patch"].encode("utf-8")),
            "test_patch_utf8_sha256": sha(row["test_patch"].encode("utf-8")),
            "fail_to_pass_count": len(row["FAIL_TO_PASS"]),
            "pass_to_pass_count": len(row["PASS_TO_PASS"]),
            "test_command": row["test_command"],
            "test_timeout_seconds": row["test_timeout"],
            "test_targets_sha256": json_digest({k: row[k] for k in ("FAIL_TO_PASS", "PASS_TO_PASS")}),
            "row_sha256": json_digest(row),
        })
    return {
        "upstream_commit": subprocess.check_output(
            ["git", "-C", str(root), "rev-parse", "HEAD"], text=True
        ).strip(),
        "upstream_file_sha256": {name: sha((root / name).read_bytes()) for name in UPSTREAM_FILES},
        "schedule_sha256": sha((HERE / "wiki_tablib_holdout.json").read_bytes()),
        "step_budget": variant["defaults"]["max_steps_per_issue"],
        "ordered_tasks": entries,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path, help="local checkout of continual-learning-bench")
    args = parser.parse_args()
    manifest = json.loads((HERE / "manifest.json").read_bytes())
    actual = snapshot(args.checkout.resolve())
    if actual != manifest["freeze"]:
        mismatched = [key for key in actual if actual[key] != manifest["freeze"].get(key)]
        raise SystemExit("Freeze mismatch: " + ", ".join(mismatched))
    print(f"PASS — {len(actual['ordered_tasks'])} ordered tasks, upstream files and local schedule verified")


if __name__ == "__main__":
    main()
