"""Check the frozen behavior of the authored policies; optionally exercise the entire stdio runner."""
import argparse
import hashlib
import importlib
import json
from pathlib import Path
import sys
import time
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from episodes import run

EXPECTED = HERE / "control-profiles.json"


def trials():
    profiles = {}
    workload = {}
    for name in run.SCENARIOS:
        module = importlib.import_module("episodes." + name)
        for split in run.SPLITS:
            events = module.build(split)
            run.validate(events)
            acts = [e for e in events if e["kind"] == "act"]
            key = f"{name}/{split}"
            profiles[key] = {}
            for policy in module.POLICIES:
                supplied = module.controls(policy, split)
                assert set(supplied) == {e["id"] for e in acts}, (key, policy)
                marks = []
                for e in acts:
                    passed, _ = module.grade(e["id"], supplied[e["id"]], split)
                    marks.append("+" if passed else "-")
                profiles[key][policy] = "".join(marks)
            last = events.index(acts[-1])
            workload[key] = {"actions": [e["id"] for e in acts], "retention_stages": last,
                             "solve_stages_per_arm": len(acts)}
    return profiles, workload


def task_key(prompt, inputs):
    payload = json.dumps([prompt.splitlines()[0], inputs], sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(payload).hexdigest()


def control_process(mapping_path):
    packet = json.load(sys.stdin)
    if packet["phase"] == "solve":
        files = Path(packet["work_dir"])
        inputs = {p.relative_to(files).as_posix(): p.read_bytes().decode("utf-8") for p in files.rglob("*") if p.is_file()}
        key = task_key(packet["prompt"], inputs)
        mapping = json.loads(Path(mapping_path).read_text())
        (files / "answer.json").write_text(json.dumps(mapping[key], ensure_ascii=False))
    print(json.dumps({"status": "ok"}))


def integrated(split, policy):
    # This calibration host knows the controls; it is never used to estimate agent performance.
    mapping = {}
    for name in run.SCENARIOS:
        module = importlib.import_module("episodes." + name)
        solutions = module.controls(policy, split)
        for event in module.build(split):
            if event["kind"] == "act":
                key = task_key(event["prompt"], event["inputs"])
                if key in mapping:
                    raise ValueError("public tasks collide")
                mapping[key] = solutions[event["id"]]
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        table = root / "control.json"
        table.write_text(json.dumps(mapping))
        argv = [sys.executable, "-B", str(Path(__file__).resolve()), "_control", str(table)]
        args = run.parse(["--scenario", "all", "--split", split, "--out", str(root/"result"),
                          "--adapter-id", "privileged-scorer-control-v2", "--adapter-json", json.dumps(argv)])
        report = run.execute(args)
        if not report["all_arms_rankable"]:
            raise ValueError("incomplete normal-entry calibration: " + repr([r for r in report["actions"] if r["status"] not in ("pass","wrong")][:2]))
        return {arm: {"assigned": data["assigned"], "passed": data["counts"].get("pass", 0)}
                for arm, data in report["arms"].items()}


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "_control":
        control_process(sys.argv[2])
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pipeline", action="store_true", help="also run dev through all three arms and the stdio interface")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    started = time.monotonic()
    profiles, workload = trials()
    if profiles != json.loads(EXPECTED.read_text()):
        raise SystemExit("control profiles differ from the release contract")
    result = {"kind": "deterministic controls; no inference", "profiles": profiles, "workload": workload,
              "scorer_seconds": round(time.monotonic()-started, 4)}
    if args.pipeline:
        start = time.monotonic()
        result["pipeline_dev_informed"] = integrated("dev", "informed")
        if any(row["assigned"] != row["passed"] for row in result["pipeline_dev_informed"].values()):
            raise SystemExit("complete informed artifacts should pass")
        result["pipeline_seconds"] = round(time.monotonic()-start, 4)
    content = json.dumps(result, indent=2, ensure_ascii=False) + "\n"
    if args.out:
        args.out.write_text(content)
    print(content, end="")


if __name__ == "__main__":
    main()
