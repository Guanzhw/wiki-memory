"""Score a frozen Wiki candidate against the original Wiki and an optional measured parent."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import sqlite3
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import run_wave as wave

FAMILIES = {"continuous": 4, "feedback": 4, "travel": 5}
FIELDS = ("input_tokens", "output_tokens", "upper_nanodollars")
MODEL = "gpt-6-luna"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def summary_path(path):
    return path if path.suffix == ".json" and not path.is_dir() else path / "effective-summary.json"


def read(path):
    return wave.unique_read(path)


def progress(path):
    """Count actual partial submissions and physical requests. Unknown totals remain null."""
    directory = summary_path(path).parent
    freeze = directory / "freeze.json"
    split = read(freeze).get("split") if freeze.is_file() else None
    shards = (directory / split / "workers").glob("*/*/ledger.sqlite3") if split else ()
    statuses = Counter()
    for shard in shards:
        if shard.parent.name == "wiki":
            with wave.study.db_at(shard, True) as db:
                statuses.update(s[0] for s in db.execute("SELECT status FROM outcomes WHERE arm='wiki'"))
    sends = Counter()
    settled = None
    receipts = directory / "receipts.sqlite3"
    if receipts.is_file():
        with wave.study.db_at(receipts, True) as db:
            sends.update(s[0] for s in db.execute("SELECT status FROM proxy_calls WHERE arm='wiki'"))
            cols = set(row[1] for row in db.execute("PRAGMA table_info(proxy_calls)"))
            if set(FIELDS) <= cols:
                values = db.execute("SELECT COUNT(*), SUM(input_tokens), SUM(output_tokens), SUM(upper_nanodollars) "
                                    "FROM proxy_calls WHERE arm='wiki' AND status='settled' AND input_tokens IS NOT NULL "
                                    "AND output_tokens IS NOT NULL AND upper_nanodollars IS NOT NULL").fetchone()
                settled = dict(zip(("covered_requests", *FIELDS), values))
    return {"status": "incomplete", "submitted_status": dict(statuses), "request_status": dict(sends),
            "known_settled": settled, "final_total_tokens": None, "final_score": None}


def verified(path, role):
    """Rebuild the published score from the sealed origin, using run_wave's original audit."""
    path = summary_path(path).resolve()
    doc = read(path)
    reference = role == "reference"
    kind = "composite-reference" if reference else "fresh-wave"
    require(doc["kind"] == kind and doc["status"] == "complete" and doc["split"] == "confirmation"
            and doc["arm"] == "wiki" and doc["model"] == MODEL
            and doc["transport"] == "original-prepaid-api", f"{role}: wrong wave or model provenance")
    projects = doc["projects"]
    require(set(projects) == set(FAMILIES), f"{role}: incomplete scenario coverage")
    fresh = Path(projects["feedback"]["origin"]).resolve()
    if reference:
        reused = {Path(projects[n]["origin"]).resolve() for n in FAMILIES if n != "feedback"}
        require(len(reused) == 1 and fresh not in reused, "composite reference must use one historical donor")
    else:
        require(fresh == path.parent, f"{role}: candidate summary names a different source run")
    root, manifest, pin = wave.validation(Path(read(fresh / "freeze.json")["eval_root"]), doc["split"])
    require(pin == doc["evaluation_manifest_sha256"], f"{role}: validation seal mismatch")
    audits, rebuilt = {}, {}
    for name, p in projects.items():
        origin = Path(p["origin"]).resolve()
        reuse = reference and name != "feedback"
        require((origin != fresh) == reuse, f"{role}: incorrect fresh/reused origin")
        if origin not in audits:
            audits[origin] = wave.inspect_wave(origin, doc["split"], reference)
        audit = audits[origin]
        actual = audit["projects"][name]
        cfg = audit["config"]
        if reuse:
            wave.borrowed_inputs(actual["fingerprint"], manifest["scenarios"][name], manifest, name)
        else:
            require(cfg["eval_manifest_sha256"] == pin and actual["fingerprint"] == manifest["scenarios"][name]
                    and cfg["arms"] == ["wiki"], f"{role}: mismatched frozen inputs or arm")
            assigned = {"feedback"} if reference else set(FAMILIES)
            require(set(audit["projects"]) == assigned, f"{role}: selected subset of origin")
        rebuilt[name] = dict(actual, origin_kind="reused" if reuse else "fresh", ledger_sha256=audit["ledger_sha256"])
    # effective independently regrades the diagnosis from that arm's sealed feedback trail.
    actual = wave.effective(rebuilt, root, manifest, pin, kind, doc["split"])
    actual["transport"] = "original-prepaid-api"
    require(actual == doc, f"{role}: published scores, costs or receipts differ from sealed evidence")
    return actual


def inspect(doc):
    """Compute submission and stage statistics from individual, unique settled receipts."""
    scored = {}
    call_ids, response_ids, invocations = set(), set(), set()
    phase_cost = {"solve": Counter(), "ingest": Counter()}
    for family, expected in FAMILIES.items():
        project = doc["projects"][family]
        actions = project["actions"]
        require(len(actions) == expected, f"{family}: wrong delivery count")
        positions = set()
        for action in actions:
            grade, provisional = action["grade"], action["provisional_grade"]
            event, pos = action["event"], action["position"]
            require(grade in ("pass", "wrong") and provisional in ("pass", "wrong"),
                    f"{family}: unknown score cannot be treated as scored")
            key = (family, event)
            require(key not in scored and pos not in positions, "duplicate event or position in family")
            positions.add(pos)
            applied = key == ("feedback", "diagnose")
            require(applied or provisional == grade, "unexpected grade modification")
            if applied:
                require(action.get("grade_source") == "sealed same-arm history-aware checker" and
                        action.get("receipt_source") == "verified sealed public_posts",
                        "diagnosis has no sealed history grade")
            counts = {"solve": Counter(), "ingest": Counter()}
            answered = 0
            for stage in action["stages"]:
                phase, ident, receipts = stage["phase"], stage["invocation"], stage["receipts"]
                require(phase in counts and ident and ident not in invocations, "duplicate or invalid stage")
                invocations.add(ident)
                if phase == "solve":
                    answered += 1
                    require(stage["position"] == pos and receipts, "submission lacks its own solve receipts")
                else:
                    require(stage["position"] < pos, "maintenance charged to an earlier action")
                c = counts[phase]
                c["stages"] += 1
                c["local_stages"] += int(not receipts)
                for receipt in receipts:
                    call, response = receipt["call_id"], receipt["response_id"]
                    require(receipt["actual_model"] == MODEL and call and response
                            and call not in call_ids and response not in response_ids,
                            "duplicate physical request or unexpected model")
                    response_ids.add(response)
                    call_ids.add(call)
                    c["requests"] += 1
                    for field in FIELDS:
                        value = receipt[field]
                        require(type(value) is int and value >= 0, f"unknown or invalid {field}")
                        c[field] += value
                    for subfield, whole in (("cached_tokens", "input_tokens"), ("reasoning_tokens", "output_tokens")):
                        value = receipt.get(subfield)
                        if value is not None:
                            require(type(value) is int and 0 <= value <= receipt[whole], f"invalid {subfield}")
                            c[subfield] += value
                            c[subfield + "_covered_requests"] += 1
            require(answered == 1, "expected one solve per action")
            for phase in counts:
                phase_cost[phase].update(counts[phase])
            row = {"project": family, "event": event, "position": pos, "primary": key != ("feedback", "before"),
                   "grade": grade, "provisional_grade": provisional, "origin_kind": project["origin_kind"]}
            for phase, values in counts.items():
                for field in ("requests", *FIELDS):
                    row[phase + "_" + field] = values[field]
            scored[key] = row
    primary = sum(x["primary"] and x["grade"] == "pass" for x in scored.values())
    all_pass = sum(x["grade"] == "pass" for x in scored.values())
    require(len(scored) == 13 and sum(x["primary"] for x in scored.values()) == 12, "wrong primary denominator")
    require((primary, all_pass) == (doc["primary"]["pass"], doc["all"]["pass"]), "score sum differs")
    total = sum(phase_cost.values(), Counter())
    for field in ("requests", *FIELDS):
        require(doc["cost"][field] == total[field], f"physical receipt sum differs: {field}")
    family_scores = {}
    for name in FAMILIES:
        family = [row for row in scored.values() if row["project"] == name]
        primary_rows = [row for row in family if row["primary"]]
        family_scores[name] = {"pass": sum(row["grade"] == "pass" for row in family), "assigned": len(family),
                               "primary_pass": sum(row["grade"] == "pass" for row in primary_rows),
                               "primary_assigned": len(primary_rows)}
    metrics = {"families": family_scores, "primary_pass": primary, "primary_assigned": 12, "all_pass": all_pass, "all_assigned": 13,
               "all_perfect": all_pass == 13, "total_tokens": total["input_tokens"] + total["output_tokens"],
               "cost": {phase: {k: values[k] for k in ("stages", "local_stages", "requests", *FIELDS)}
                        for phase, values in phase_cost.items()}}
    for phase, values in phase_cost.items():
        for subfield in ("cached_tokens", "reasoning_tokens"):
            covered = values[subfield + "_covered_requests"]
            metrics["cost"][phase][subfield + "_covered_requests"] = covered
            metrics["cost"][phase][subfield + "_known"] = values[subfield] if covered else None
    return metrics, scored, call_ids, response_ids


def decide(docs):
    reference = docs["reference"]
    measured, events = {}, {}
    seen_calls, seen_responses = set(), set()
    protocol = ("evaluation_manifest_sha256", "split", "model", "arm")
    fingerprints = {p: f["fingerprint"] for p, f in reference["projects"].items()}
    for role, doc in docs.items():
        require(all(doc[k] == reference[k] for k in protocol) and
                {p: v["fingerprint"] for p, v in doc["projects"].items()} == fingerprints,
                "cannot compare across validation versions, scenarios or models")
        score, rows, calls, responses = inspect(doc)
        require(calls.isdisjoint(seen_calls) and responses.isdisjoint(seen_responses),
                "a physical receipt was credited to two compared conditions")
        seen_calls.update(calls)
        seen_responses.update(responses)
        measured[role], events[role] = score, rows
    order = sorted(events["reference"], key=lambda pair: (pair[0], events["reference"][pair]["position"]))
    require(all({k: v["position"] for k, v in rows.items()} ==
                {k: v["position"] for k, v in events["reference"].items()} for rows in events.values()),
            "paired event keys or order differ")
    rank = lambda role: (measured[role]["primary_pass"], -measured[role]["total_tokens"])
    winner = "incumbent" if "incumbent" in measured and rank("incumbent") >= rank("reference") else "reference"
    if rank("candidate") > rank(winner):
        winner = "candidate"
    candidate = measured["candidate"]
    numerator, denominator = candidate["total_tokens"], measured["reference"]["total_tokens"]
    require(denominator > 0, "original Wiki has no measured tokens")
    perfect = candidate["primary_pass"] == 12
    return {"status": "complete", "selected": winner, "model": reference["model"], "split": reference["split"],
            "evaluation_manifest_sha256": reference["evaluation_manifest_sha256"], "conditions": measured,
            "original_wiki_tokens": denominator, "candidate_tokens": numerator, "token_ratio": numerator/denominator,
            "strict_under_30_percent": 10*numerator < 3*denominator, "primary_perfect": perfect,
            "goal_met": perfect and 10*numerator < 3*denominator, "all_13_perfect": candidate["all_perfect"],
            "rows": [dict(condition=role, **events[role][key]) for key in order for role in docs]}


def write_report(path, result):
    path.mkdir(parents=True, exist_ok=True)
    if result["status"] == "complete":
        rows = result["rows"]
        with tempfile.NamedTemporaryFile("w", dir=path, encoding="utf-8", newline="", delete=False) as f:
            writer = csv.DictWriter(f, fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)
        Path(f.name).replace(path / "per-action.csv")
    else:
        (path / "per-action.csv").unlink(missing_ok=True)
    wave.study.save(path / "decision.json", result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("candidate", "reference", "incumbent", "out"):
        parser.add_argument("--" + arg, type=Path, required=arg != "incumbent")
    args = parser.parse_args()
    paths = {k: getattr(args, k) for k in ("reference", "candidate", "incumbent") if getattr(args, k)}
    missing = {k: progress(p) for k, p in paths.items() if not summary_path(p).is_file()}
    if missing:
        result = {"status": "incomplete", "selected": None, "goal_met": None, "pending": missing}
    else:
        result = decide({k: verified(p, k) for k, p in paths.items()})
    write_report(args.out, result)
    print(json.dumps({k: v for k, v in result.items() if k not in ("conditions", "rows")}, ensure_ascii=False))
    return 0 if result["status"] == "complete" else 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, sqlite3.Error, ValueError, KeyError) as exc:
        print("unable to verify decision: " + str(exc), file=sys.stderr)
        raise SystemExit(2)
