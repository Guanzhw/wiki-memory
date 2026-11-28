"""Re-grade the saved build-time smoke artifacts with this release's pinned checkers."""
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import suite


def main():
    record = json.loads((HERE / "handoff-smoke.json").read_text())
    case, = suite.load_cases("smoke")
    assert case["id"] == record["task"]
    for row in record["results"]:
        asset = HERE / row["archive"]
        if hashlib.sha256(asset.read_bytes()).hexdigest() != row["sha256"]:
            raise ValueError(f"artifact checksum differs: {asset.name}")
        with TemporaryDirectory() as tmp, ZipFile(asset) as stored:
            stored.extractall(tmp)
            passed, reason = suite.grade_detail(case, tmp)
        print(row["arm"], "pass" if passed else "wrong", reason)
        if passed != row["passed"]:
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
