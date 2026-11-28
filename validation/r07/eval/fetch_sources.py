"""Verify the vendored upstream source subset. --fetch restores missing/changed files."""

import argparse
import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import quote
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent / "vendor"
VENDOR = ROOT / "agent-memory-bench"
COMMIT = "f460123bf7cc951bf09af8ccb37135d365c42211"
BASE = "https://raw.githubusercontent.com/GiulioDER/agent-memory-bench"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="download only missing or altered files")
    args = parser.parse_args()
    source = json.loads((ROOT / "source-lock.json").read_bytes())
    if source["commit"] != COMMIT:
        parser.error("The source lock is not for the pinned revision")
    hashes = source["sha256"]
    changed = 0
    unresolved = []
    for name, digest in hashes.items():
        path = VENDOR / name
        if path.is_file() and not path.is_symlink() and hashlib.sha256(path.read_bytes()).hexdigest() == digest:
            continue
        if not args.fetch:
            unresolved.append(name)
            continue
        with urlopen(f"{BASE}/{COMMIT}/{quote(name)}", timeout=30) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"Upstream SHA-256 mismatch: {name}")
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            tmp.write(data)
        os.replace(tmp.name, path)
        changed += 1
    if unresolved:
        raise SystemExit("Missing or altered pinned files: " + ", ".join(unresolved))
    print(f"Verified {len(hashes)} upstream files at {COMMIT}, restored {changed}.")


if __name__ == "__main__":
    main()
