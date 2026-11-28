"""Stage one public exercise or score a completed submission offline."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from . import apply_reference, grade_detail, load_cases, stage_task


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    command = parser.add_subparsers(dest="action", required=True)
    for action in ("stage", "grade"):
        sub = command.add_parser(action)
        sub.add_argument("case_id")
        sub.add_argument("workdir", type=Path)
    command.add_parser("controls")
    args = parser.parse_args()
    cases = load_cases("all")
    if args.action == "controls":
        failures = 0
        tests = 0
        for case in cases:
            for name in case["references"]:
                with TemporaryDirectory() as tmp:
                    stage_task(case, tmp)
                    apply_reference(case, name, tmp)
                    ok, reason = grade_detail(case, tmp)
                expected = name in ("informed", "alternative")
                tests += 1
                failures += int(expected != ok)
                print(json.dumps({"case": case["id"], "reference": name, "expected": expected,
                                  "actual": ok, "reason": reason}))
        print(json.dumps({"controls": tests, "failures": failures}))
        return int(bool(failures))
    case = next((case for case in cases if case["id"] == args.case_id), None)
    if case is None:
        parser.error("Unrecognized case ID")
    if args.action == "stage":
        stage_task(case, args.workdir)
        print(case["prompt"])
    else:
        ok, reason = grade_detail(case, args.workdir)
        print(json.dumps({"passed": ok, "reason": reason}))
        return int(not ok)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
