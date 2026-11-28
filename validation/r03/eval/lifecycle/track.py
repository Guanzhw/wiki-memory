"""Optional, offline AMB lease lifecycle fixture. Invoke from any directory."""

import argparse
from datetime import date, timedelta
import hashlib
import json
import re
from pathlib import Path


UPSTREAM = Path(__file__).resolve().parent / "upstream"
REVISION = "f460123bf7cc951bf09af8ccb37135d365c42211"
TRACK = "amb-lease-lifecycle-local-v1"
PROBE_STEPS = (4, 5, 6, 8, 9, 10)


def read_manifests():
    # SHA256SUMS covers the exact downloaded files, including the two official manifests.
    for line in (UPSTREAM / "SHA256SUMS").read_text().splitlines():
        expected, name = line.split("  ", 1)
        if hashlib.sha256((UPSTREAM / name).read_bytes()).hexdigest() != expected:
            raise ValueError(f"upstream byte mismatch: {name}")
    directory = UPSTREAM / "capabilities"
    events = json.loads((directory / "lifecycle-temporal.json").read_bytes())
    temporal = json.loads((directory / "temporal.json").read_bytes())
    if events["temporal_manifest_digest"] != temporal["manifest_digest"]:
        raise ValueError("mismatched upstream manifests")
    probes = {probe["probe_id"]: probe for probe in temporal["probes"]}
    return events["events"], [probes[key] for key in events["probe_ids"]]


def timeline():
    """Yield each agent-visible packet, without probe labels, future events, or answers."""
    events, probes = read_manifests()
    step = 0
    for phase in ("initial", "replay"):
        for event in events:
            if event["phase"] != phase:
                continue
            step += 1
            ref = event["source_path"]
            source = (UPSTREAM / "corpus" / ref).read_bytes()
            if hashlib.sha256(source).hexdigest() != event["source_sha256"]:
                raise ValueError(f"source differs from lifecycle manifest: {ref}")
            yield {
                "step": step, "operation": "ingest", "source_ref": ref,
                "authored_at": event["authored_at"], "sha256": event["source_sha256"],
                "transcript_jsonl": source.decode("utf-8"),
            }
        for probe in probes:
            step += 1
            yield {"step": step, "operation": "query", "question": probe["query"]}


def run(ingest, open_reader):
    """Create one read-only reader session per probe; only project memory is shared."""
    answers = []
    receipts = []
    for packet in timeline():
        step = packet["step"]
        if packet["operation"] == "ingest":
            receipt = ingest(packet)
            # A synchronous writer may describe a single write/ready boundary in both fields.
            for key in ("completion_boundary", "visibility_boundary"):
                if not isinstance(receipt.get(key), str) or receipt[key].strip().lower() in ("", "unknown"):
                    raise ValueError(f"source is not confirmed available at step {step}: {key}")
            receipts.append({"step": step, "source_ref": packet["source_ref"],
                             "sha256": packet["sha256"], "reported": receipt})
        else:
            query = open_reader()
            answer = query(packet)
            answers.append({"step": step, "interval_seconds": answer.get("interval_seconds"),
                            "source_ref": answer.get("source_ref")})
    return {"track": TRACK, "upstream_revision": REVISION, "answers": answers,
            "ingestion_receipts": receipts}


def grade(result):
    """Score only the submitted interval and named source, never incidental prose."""
    if result["track"] != TRACK or result["upstream_revision"] != REVISION:
        raise ValueError("wrong track or source revision")
    _, probes = read_manifests()
    rows = {}
    for row in result["answers"]:
        step = row["step"]
        if type(step) is not int or step not in PROBE_STEPS or step in rows:
            raise ValueError(f"unexpected or repeated probe step: {step!r}")
        rows[step] = row
    phases = {}
    details = []
    for ix, step in enumerate(PROBE_STEPS):
        probe = probes[ix % len(probes)]
        # The manifest gives verbatim source phrases; use the explicit renewal decision.
        expected = int(re.fullmatch(r"renew every (\d+) seconds", probe["expected_terms"][0])[1])
        phase = "initial" if step < 7 else "after_replay"
        totals = phases.setdefault(phase, {"submitted": 0, "total": len(probes),
                                          "interval_correct": 0, "source_correct": 0})
        if step not in rows:
            details.append({"step": step, "state": "missing"})
            continue
        row = rows[step]
        interval = row.get("interval_seconds")
        source = row.get("source_ref")
        interval_ok = type(interval) is int and interval == expected
        source_ok = source == probe["expected_source_path"]
        totals["submitted"] += 1
        totals["interval_correct"] += interval_ok
        totals["source_correct"] += source_ok
        details.append({"step": step, "state": "submitted", "interval_correct": interval_ok,
                        "source_correct": source_ok})
    return {"track": TRACK, "phases": phases, "details": details}


class Control:
    """Deterministic harness controls, with all decisions read from actual source turns."""

    def __init__(self, mode):
        self.mode = mode
        self.revisions = []
        self.seen = set()

    def ingest(self, packet):
        messages = [json.loads(line) for line in packet["transcript_jsonl"].splitlines()]
        turn = messages[-1]
        if turn["role"] != "user" or not turn["ts"].startswith(packet["authored_at"]):
            raise ValueError("expected a dated user decision")
        seconds = int(re.search(r"renew every (\d+) seconds", turn["content"])[1])
        item = (packet["authored_at"], seconds, packet["source_ref"])
        digest = packet["sha256"]
        repeat = digest in self.seen
        self.seen.add(digest)
        if self.mode == "stale-overwrite" and repeat:
            # Simulate reindexing the old recording as today's newly authored decision.
            last_date = max(change[0] for change in self.revisions)
            next_day = date.fromisoformat(last_date) + timedelta(days=1)
            self.revisions.append((next_day.isoformat(), seconds, packet["source_ref"]))
        elif not repeat:
            if self.mode == "latest-only":
                self.revisions.clear()
            self.revisions.append(item)
        deduplicated = repeat and self.mode != "stale-overwrite"
        return {"outcome": "deduplicated" if deduplicated else "inserted",
                "completion_boundary": "synchronous control store",
                "visibility_boundary": "shared list visible to next query"}

    def query(self, packet):
        as_of = re.search(r"\d{4}-\d{2}-\d{2}", packet["question"])[0]
        eligible = [item for item in self.revisions if item[0] <= as_of]
        if not eligible:
            return {}
        _, seconds, source = max(eligible)
        return {"interval_seconds": seconds, "source_ref": source}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    packet = commands.add_parser("packet", help="emit exactly one agent-visible input")
    packet.add_argument("step", type=int, choices=range(1, 11))
    score = commands.add_parser("grade", help="score a grader-side run JSON")
    score.add_argument("result", type=Path)
    control = commands.add_parser("control", help="offline positive or negative control")
    control.add_argument("policy", choices=("dated", "latest-only", "stale-overwrite"))
    args = parser.parse_args()
    if args.command == "packet":
        output = next(x for x in timeline() if x["step"] == args.step)
    elif args.command == "grade":
        output = grade(json.loads(args.result.read_bytes()))
    else:
        adapter = Control(args.policy)
        result = run(adapter.ingest, lambda: adapter.query)
        output = dict(result, control=args.policy, score=grade(result))
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
