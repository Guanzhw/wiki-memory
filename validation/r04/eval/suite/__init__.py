"""Host-side loader for the pinned Agent Memory Bench transfer cases."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

SUITE_ROOT = Path(__file__).resolve().parent
VENDOR_ROOT = SUITE_ROOT.parent / "vendor" / "agent-memory-bench"
LOCK_PATH = VENDOR_ROOT.parent / "source-lock.json"


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _json(path):
    return json.loads(path.read_bytes())


def load_cases(split="smoke"):
    manifest = _json(SUITE_ROOT / "manifest.json")
    if split not in ("smoke", "dev", "confirmation", "all"):
        raise ValueError(f"Unknown transfer split {split!r}")
    cases = []
    for row in manifest["cases"]:
        if split == "smoke" and row["id"] not in manifest["smoke"]:
            continue
        if split in ("dev", "confirmation") and row["split"] != split:
            continue
        task = _json(VENDOR_ROOT / row["prompt_source"])
        if task["task_id"] != row["id"]:
            raise ValueError(f"Task ID mismatch for {row['id']}")
        cases.append({**row, "prompt": task["prompt"]})
    return cases


def _directory_members(prefix, lock):
    return {rel for rel in lock if rel.startswith(prefix + "/")}


def _exact_tree(prefix, lock):
    root = VENDOR_ROOT / prefix
    if not root.is_dir() or root.is_symlink():
        raise ValueError(f"Missing or invalid pinned directory: {prefix}")
    expected = _directory_members(prefix, lock)
    actual = set()
    for path in root.rglob("*"):
        if path.is_symlink():
            raise ValueError(f"Unexpected symlink under {prefix}")
        if path.is_file():
            actual.add(path.relative_to(VENDOR_ROOT).as_posix())
    if not expected or actual != expected:
        raise ValueError(f"Pinned tree membership mismatch: {prefix}")
    return expected


def case_fingerprint(case):
    """Verify every dependency against the pin and hash the full case definition."""
    lock = _json(LOCK_PATH)
    hashes = lock["sha256"]
    manifest = _json(SUITE_ROOT / "manifest.json")
    files = set(manifest["shared_dependencies"])
    files.update(case["sessions"])
    files.update(case["references"].values())
    files.update((case["prompt_source"], case["checker"]))
    files.update(_exact_tree(case["public_tree"], hashes))
    files.update(_exact_tree(case["oracle"], hashes))
    for name in files:
        path = VENDOR_ROOT / name
        if path.is_symlink() or _digest(path.read_bytes()) != hashes[name]:
            raise ValueError(f"Pinned source checksum mismatch: {name}")
    record = {
        "schema": manifest["schema"],
        "revision": lock["commit"],
        "case": case,
        "bytes": {name: hashes[name] for name in sorted(files)},
        "loader": _digest(Path(__file__).read_bytes()),
        "worker": _digest((SUITE_ROOT / "_official.py").read_bytes()),
    }
    return _digest(json.dumps(record, sort_keys=True, separators=(",", ":")).encode())


def read_histories(case):
    """Return verbatim JSONL bodies without provenance filenames or private labels."""
    case_fingerprint(case)
    return [(VENDOR_ROOT / name).read_bytes().decode("utf-8") for name in case["sessions"]]


def stage_task(case, workdir):
    """Materialize only the upstream public tree at a fresh, caller-selected location."""
    case_fingerprint(case)
    workdir = Path(workdir)
    if workdir.exists() and any(workdir.iterdir()):
        raise ValueError("The public work directory must be empty")
    shutil.copytree(VENDOR_ROOT / case["public_tree"], workdir, dirs_exist_ok=True)


def _official(case, workdir, operation, reference=None):
    case_fingerprint(case)
    command = [
        sys.executable, "-I", "-B", str(SUITE_ROOT / "_official.py"),
        operation, str(Path(workdir).resolve()), str(VENDOR_ROOT),
    ]
    if operation == "apply":
        command.append(case["references"][reference])
    else:
        command.extend([case["checker"], case["oracle"]])
    # Only standard runtime environment reaches the grader or artifact subprocess.
    env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "WINDIR", "TMPDIR", "TEMP", "TMP")
           if key in os.environ}
    result = subprocess.run(command, env=env, capture_output=True, text=True, check=True)
    return json.loads(result.stdout)


def apply_reference(case, name, workdir):
    """Apply an upstream reference to a scratch tree; only for scorer qualification."""
    _official(case, workdir, "apply", name)


def grade_task(case, workdir):
    """Return official pass/fail. Missing or altered evaluator inputs raise an error."""
    return grade_detail(case, workdir)[0]


def grade_detail(case, workdir):
    """Host-only version of grade_task retaining the original checker's reason."""
    ok, reason = _official(case, workdir, "grade")
    if not isinstance(ok, bool) or not isinstance(reason, str):
        raise ValueError("Unexpected result from upstream checker")
    return ok, reason
