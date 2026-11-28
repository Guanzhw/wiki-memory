#!/usr/bin/env python3
"""Offline release qualification with real executable upstream task checkers."""
import argparse
import hashlib
import json
import statistics
import tempfile
import time
from pathlib import Path

import suite

ROOT = Path(__file__).resolve().parent


def trial():
    trace = []
    for case in suite.load_cases("all"):
        for name in case["references"]:
            with tempfile.TemporaryDirectory() as tmp:
                work = Path(tmp)
                suite.stage_task(case, work)
                suite.apply_reference(case, name, work)
                start = time.perf_counter()
                passed = suite.grade_task(case, work)
                elapsed = time.perf_counter() - start
            trace.append({"id": case["id"], "reference": name, "passed": passed,
                          "expected": name in ("informed", "alternative"), "grade_seconds": round(elapsed, 5)})
    return trace


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    start = time.perf_counter()
    runs = [trial() for _ in range(args.repeat)]
    mismatches = [r for run in runs for r in run if r["passed"] != r["expected"]]
    sizes = {}
    for split in ("smoke", "dev", "confirmation"):
        cases = suite.load_cases(split)
        histories = [doc for case in cases for doc in suite.read_histories(case)]
        sizes[split] = {"tasks": len(cases), "wiki_ingest_sessions": len(histories),
                        "history_utf8_bytes": sum(len(doc.encode()) for doc in histories),
                        "solve_sessions_per_arm": len(cases)}
    result = {"kind": "checker qualification; no inference",
              "manifest_sha256": hashlib.sha256((ROOT/"suite/manifest.json").read_bytes()).hexdigest(),
              "repeat": args.repeat, "distinct_controls": len(runs[0]), "checks": sum(map(len,runs)),
              "unexpected": len(mismatches), "elapsed_seconds": round(time.perf_counter() - start, 5),
              "grade_seconds_median": round(statistics.median(r["grade_seconds"] for run in runs for r in run), 5),
              "sizes": sizes, "first_trial": runs[0]}
    text = json.dumps(result, indent=2) + "\n"
    if args.json:
        args.json.write_text(text)
    print(text, end="")
    return 1 if mismatches else 0


if __name__ == "__main__":
    raise SystemExit(main())
