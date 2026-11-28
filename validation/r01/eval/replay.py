#!/usr/bin/env python3
"""Re-evaluate a reader on exactly the frozen memory of a completed smoke/dev run."""
import argparse
import contextlib
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import sqlite3
import sys
import zipfile

import run_eval as runner

MODE = "frozen-writer-reader-replay/1"
FIXTURE_MODE = "published-development-fixture-reader-replay/1"
EVIDENCE = Path(__file__).resolve().parent / "evidence"
MANIFEST_SHA256 = "3dfb8061cce31e7e93b96dae1ac0b32f44e5a50c64d13e0c6fae79fd5e37ec93"
HISTORY_SHA256 = (
    "4dd9a3a17e95ea9db4711f723b7fa48a43340c3930a098676c63964c90de526b",
    "abe66f7444411a726b5e7f7a0dc5d3c1516291a880cfe9d521ff0c5445ee8102",
    "b26e74c7ec8b395c2be1e64311f5d81e6ab389177a9fbc7ca041d0e45ffe2d38",
    "9e3a3a89a80e62822fe223b7136c963e46cddc2e227c230d1cac3459491704b5",
)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def verify_zip(blob):
    if not blob:
        raise ValueError("missing source memory snapshot")
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        for entry in archive.infolist():
            path = PurePosixPath(entry.filename)
            if path.is_absolute() or ".." in path.parts or "\\" in entry.filename:
                raise ValueError("invalid source memory snapshot path")
        if archive.testzip() is not None:
            raise ValueError("invalid source memory snapshot CRC")


def validated_source(db, args, suite):
    row = db.execute("SELECT body FROM config WHERE id=1").fetchone()
    if row is None:
        raise ValueError("missing donor configuration")
    source = json.loads(row[0])
    if (source.get("protocol") != runner.PROTOCOL or source.get("runner_sha256") != runner.digest(Path(runner.__file__))
            or source.get("mode") is not None):
        raise ValueError("incompatible donor protocol or runner")
    if not args.same_writer_id or not args.same_writer_id.strip() or source["adapter_id"] != args.same_writer_id:
        raise ValueError("declared writer identity differs from donor")
    _, files = runner.command_identity(source["argv"])
    if files != source["adapter_files"]:
        raise ValueError("pinned donor writer files changed or disappeared")
    if source["split"] not in ("smoke", "dev") or args.arm not in source["arms"]:
        raise ValueError("use an original smoke or dev donor containing the selected arm")
    if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
        raise ValueError("donor ledger failed SQLite integrity check")
    cases = suite.load_cases(source["split"])
    fingerprints = {c["id"]: suite.case_fingerprint(c) for c in cases}
    if fingerprints != source["tasks"] or list(fingerprints) != source["order"]:
        raise ValueError("task selection, order or content differs from the complete donor split")

    rows = []
    for case in cases:
        task = case["id"]
        result = db.execute("SELECT status FROM results WHERE task=? AND arm=?", (task, args.arm)).fetchone()
        if not result or result[0] not in ("pass", "wrong"):
            raise ValueError("donor must have a complete graded selected arm: " + task)
        stages = db.execute("SELECT ordinal,status,elapsed,metrics,request,observation,snapshot FROM stages "
                            "WHERE task=? AND arm=? AND phase='ingest' ORDER BY ordinal", (task, args.arm)).fetchall()
        histories = suite.read_histories(case)
        if [r[0] for r in stages] != list(range(1, len(histories) + 1)):
            raise ValueError("missing or extra donor ingestion stage: " + task)
        for row, history in zip(stages, histories):
            n, status, elapsed, metrics, request, observation, blob = row
            if status != "ok" or elapsed is None or metrics is None:
                raise ValueError("incomplete donor ingestion: " + task)
            request, observation = json.loads(request), json.loads(observation)
            expected_executor = "verbatim-copy" if args.arm == "raw" else "adapter"
            if (request.get("phase") != "ingest" or request.get("arm") != args.arm or
                    observation.get("executor") != expected_executor or
                    observation.get("history_bytes_available") != len(history.encode())):
                raise ValueError("donor ingestion evidence mismatch: " + task)
            verify_zip(blob)
            record = {"task": task, "ordinal": n, "snapshot_sha256": sha(blob),
                      "history_sha256": sha(history.encode()), "original_elapsed_seconds": elapsed,
                      "original_metrics": json.loads(metrics)}
            rows.append((record, blob))
    if not rows:
        raise ValueError("selected donor contains no ingest stages")
    return source, cases, rows


def bundled_source(args, suite):
    if args.arm != "wiki" or args.same_writer_id:
        raise ValueError("bundled smoke is wiki reader-only; it cannot assert a production writer identity")
    raw = (EVIDENCE / "handoff-smoke.json").read_bytes()
    if sha(raw) != MANIFEST_SHA256:
        raise ValueError("bundled smoke evidence manifest digest differs")
    manifest = json.loads(raw)
    cases = suite.load_cases("smoke")
    if len(cases) != 1 or cases[0]["id"] != manifest["task"]:
        raise ValueError("bundled smoke task selection differs")
    case = cases[0]
    fingerprint = suite.case_fingerprint(case)
    if fingerprint != manifest["graded_with_suite_fingerprint"]:
        raise ValueError("bundled smoke task fingerprint differs")
    histories = tuple(sha(h.encode()) for h in suite.read_histories(case))
    archives = manifest["wiki_write_snapshots"]
    if histories != HISTORY_SHA256 or [a["ordinal"] for a in archives] != list(range(1, len(histories) + 1)):
        raise ValueError("bundled smoke source histories or snapshot order differ")
    rows = []
    for archive, history in zip(archives, histories):
        ordinal = archive["ordinal"]
        blob = (EVIDENCE / "smoke-artifacts" / f"wiki-write-{ordinal}.zip").read_bytes()
        if sha(blob) != archive["sha256"]:
            raise ValueError("bundled smoke snapshot digest differs")
        verify_zip(blob)
        rows.append(({"task": case["id"], "ordinal": ordinal, "snapshot_sha256": archive["sha256"],
                      "history_sha256": history, "original_elapsed_seconds": None, "original_metrics": {}}, blob))
    wiki = next(r for r in manifest["results"] if r["arm"] == "wiki")
    source = {"mode": FIXTURE_MODE, "fixture": "assisted-smoke/xs-join-batch/1",
              "manifest_sha256": MANIFEST_SHA256, "split": "smoke", "order": [case["id"]],
              "tasks": {case["id"]: fingerprint}, "original_build": {
                  "method": manifest["type"], "scope": manifest["scope"], "timing": manifest["timing"],
                  "usage_metrics": manifest["usage_metrics"], "ingest_wall_seconds": wiki["ingest_wall_seconds"],
                  "collection_runner_sha256": manifest["collection_runner_sha256"]}}
    return source, cases, rows


def copy_cache(db, config, arm, rows):
    prior = db.execute("SELECT body FROM config WHERE id=1").fetchone()
    if prior and prior[0] != runner.dump(config):
        raise ValueError("existing replay binding differs; use a new output directory")
    with db:
        if not prior:
            db.execute("INSERT INTO config VALUES(1,?)", (runner.dump(config),))
        for record, blob in rows:
            key = (record["task"], arm, "ingest", record["ordinal"])
            observed = {"executor": "reused-frozen-snapshot", **record}
            if prior:
                row = db.execute("SELECT status,snapshot,observation,metrics,elapsed FROM stages WHERE task=? "
                                 "AND arm=? AND phase=? AND ordinal=?", key).fetchone()
                if (not row or row[0] != "ok" or sha(row[1]) != record["snapshot_sha256"] or
                        row[2:] != (runner.dump(observed), None, None)):
                    raise ValueError("replay cache differs from pinned donor")
            else:
                db.execute("INSERT INTO stages(task,arm,phase,ordinal,status,snapshot,observation) "
                           "VALUES(?,?,?,?,'ok',?,?)", (*key, blob, runner.dump(observed)))


def publish(db, out, config, rows, cases):
    arm = config["arm"]
    report = runner.summarize(db, cases, [arm])
    # These are inherited causal inputs, not requests with an elapsed time of zero.
    report["arms"][arm]["phases"].pop("ingest")
    original_seconds = (sum(r["original_elapsed_seconds"] for r, _ in rows)
                        if config["mode"] == MODE else config["fixture"]["original_build"]["ingest_wall_seconds"])
    report.update(mode=config["mode"], protocol=runner.PROTOCOL, donor=config["donor"], arm=arm,
                  writer_id=config["writer_id"], solver_id=config["solver_id"],
                  reused_ingestion=[record for record, _ in rows],
                  original_ingest_seconds=original_seconds, new_ingest_calls=0,
                  binding_sha256=sha(runner.dump(config).encode()))
    if config["mode"] == FIXTURE_MODE:
        report["published_development_fixture"] = config["fixture"]
    temporary = out / "replay-summary.json.tmp"
    temporary.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(out / "replay-summary.json")
    return report


def execute(args, suite):
    out = args.out.resolve()
    argv, files = runner.command_identity(json.loads(args.adapter_json))
    if any(name not in os.environ for name in args.pass_env):
        raise ValueError("explicitly requested host environment variable is absent")
    if args.bundled_smoke:
        donor = None
        if out == EVIDENCE or EVIDENCE in out.parents or out in EVIDENCE.parents:
            raise ValueError("write the replay in a separate output directory")
        source, cases, rows = bundled_source(args, suite)
    else:
        donor = args.donor.resolve()
        if donor == out or donor in out.parents or out in donor.parents:
            raise ValueError("donor and output must be distinct, non-nested run directories")
        with (donor / "run.lock").open("rb") as donor_lock:
            fcntl.flock(donor_lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            uri = (donor / "ledger.sqlite3").as_uri() + "?mode=ro"
            with contextlib.closing(sqlite3.connect(uri, uri=True)) as db:
                source, cases, rows = validated_source(db, args, suite)
    config = {"mode": FIXTURE_MODE if args.bundled_smoke else MODE,
              "protocol": runner.PROTOCOL, "runner_sha256": runner.digest(Path(runner.__file__)),
              "replay_sha256": runner.digest(Path(__file__)), "donor": str(donor) if donor else None,
              "source_config_sha256": sha(runner.dump(source).encode()), "split": source["split"],
              "tasks": source["tasks"], "order": source["order"], "arm": args.arm,
              "writer_id": args.same_writer_id, "writer_files": source.get("adapter_files"),
              "reused_stage_manifest_sha256": sha(runner.dump([r for r, _ in rows]).encode()),
              "solver_id": args.solver_id, "argv": argv, "adapter_files": files,
              "pass_env_names": sorted(args.pass_env)}
    if args.bundled_smoke:
        config["fixture"] = source
    out.mkdir(parents=True, exist_ok=True)
    if (out / "ledger.sqlite3").exists():
        raise ValueError("output already contains a full run")
    with (out / "run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with contextlib.closing(sqlite3.connect(out / "replay.sqlite3")) as db:
            db.executescript(runner.SCHEMA)
            copy_cache(db, config, args.arm, rows)
            try:
                for case in cases:
                    runner.run_case(db, case, args.arm, argv, args.pass_env, suite)
            finally:
                report = publish(db, out, config, rows, cases)
    return report


def parse(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--donor", type=Path, help="original completed full smoke/dev split")
    source.add_argument("--bundled-smoke", action="store_true",
                        help="evaluate only the reader on the bundled development snapshot")
    p.add_argument("--out", type=Path, required=True, help="separate replay output directory")
    p.add_argument("--arm", choices=("wiki", "raw"), default="wiki")
    p.add_argument("--same-writer-id",
                   help="explicitly assert writer/model/config are unchanged; must match donor --adapter-id")
    p.add_argument("--solver-id", required=True, help="pinned candidate reader and model identity")
    p.add_argument("--adapter-json", required=True, help="solver adapter JSON command array")
    p.add_argument("--pass-env", action="append", default=[])
    return p.parse_args(argv)


if __name__ == "__main__":
    import suite
    try:
        report = execute(parse(), suite)
    except (OSError, ValueError, sqlite3.Error, zipfile.BadZipFile) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(2)
    print(json.dumps({"mode": report["mode"], "reused_stages": len(report["reused_ingestion"]),
                      "counts": report["arms"][report["arm"]]["counts"]}))
    sys.exit(0 if report["all_arms_rankable"] else 1)
