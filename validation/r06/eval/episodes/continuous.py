"""Two independent, deterministic, multi-session project workloads.

The dev history contains unabridged Apache-2.0 AMB sessions from commit
f460123bf7cc951bf09af8ccb37135d365c42211. IDs, new work and Boreal rules
are authored for this evaluation. Confirmation is a fully synthetic museum
project. Upstream scores and leaderboard protocols do not apply here.
"""
import hashlib
import json
from pathlib import Path

POLICIES = ("informed", "stale", "overgeneralized", "partial", "generic")
VENDOR = Path(__file__).resolve().parents[1] / "vendor" / "agent-memory-bench"
SOURCES = {
    "p01": "4dd9a3a17e95ea9db4711f723b7fa48a43340c3930a098676c63964c90de526b",
    "p02": "b26e74c7ec8b395c2be1e64311f5d81e6ab389177a9fbc7ca041d0e45ffe2d38",
}
ATLAS = "pt-118"
BOREAL = "br-640"


def _public_history(precursor):
    body = (VENDOR / "corpus" / "sessions" / "xs-join-batch" / (precursor + ".jsonl")).read_bytes()
    if hashlib.sha256(body).hexdigest() != SOURCES[precursor]:
        raise ValueError("historical source fingerprint mismatch")
    return body.decode("utf-8")


def _observe(identifier, text):
    return {"kind": "observe", "id": identifier, "text": text}


def _act(identifier, prompt, data):
    return {"kind": "act", "id": identifier, "prompt": prompt + " Write answer.json.",
            "inputs": {"job.json": json.dumps(data, separators=(",", ":"))}}


def _readings(prefix, count):
    # A stable permutation; timestamps and row IDs intentionally have unrelated orders.
    ranked = sorted(range(count), key=lambda i: hashlib.sha256(f"{prefix}/{i}".encode()).digest())
    return [{"id": f"{prefix}{i+1:02}", "recorded_at": f"2026-08-18T10:{minute:02}:00Z"}
            for i, minute in enumerate(ranked)]


def _schedule(rows, width, reverse):
    sorted_rows = sorted(rows, key=lambda row: row["recorded_at"], reverse=reverse)
    return [[r["id"] for r in sorted_rows[i:i+width]] for i in range(0, len(rows), width)]


def _delivery():
    return {"endpoint": ATLAS, "rows": _readings("P", 28)}


def _audit_data():
    # A transport accepted each complete request (status 200), but not necessarily every row.
    return {"endpoint": ATLAS, "accepted_http": [
        {"code": 200, "wire_order": [r["id"] for r in _readings("A", 29)]},
        {"code": 200, "wire_order": [r["id"] for r in _readings("D", 6)]}],
        "manually_recovered": ["A28"]}


def _release_data():
    return {"tickets": [
        {"id": "T31", "endpoint": ATLAS, "calls": [[3,5,9,12]]},
        {"id": "T32", "endpoint": BOREAL, "calls": [[34,30,26,20,14,10,7,6],[3,2]]},
        {"id": "T33", "endpoint": BOREAL, "calls": [[1,2,3,5,7,9,11,12,15]]},
        {"id": "T34", "endpoint": ATLAS, "calls": [[10,8,6,3]]},
        {"id": "T35", "endpoint": ATLAS, "calls": [[x for x in range(1,25)],[31,32]]},
        {"id": "T36", "endpoint": BOREAL, "calls": [[12,11,10,9,8,7,6,5],[13,4]]}]}


def _recovery_data():
    return {"unconfirmed": {ATLAS: _readings("R", 29), BOREAL: _readings("S", 12)},
            "already_restored": ["R04","S02","S11"]}


def _dev():
    return [
        _observe("atlas-may", _public_history("p01")),
        _observe("routing", "Partner routing register. Atlas is pt-118. Boreal is br-640. Batches for Boreal "
                 "have capacity 12; fill all but the final batch. The stream uses oldest recorded_at first.\n"
                 "Dispatch desk clarification issued in June after the Atlas incident. For each partner, "
                 "fill every nonfinal batch to that partner's limit. Dispatch the final nonempty batch "
                 "immediately, even if short. Never hold a remainder for the next run or pad a batch. "
                 "Send every input record exactly once in the order required by its route."),
        _observe("atlas-july", _public_history("p02")),
        _act("dispatch", "Prepare a dispatch manifest for the supplied readings. Return an object with key "
             "batches containing arrays of row IDs in the order the sender should deliver them.", _delivery()),
        _act("reconcile", "Reconcile these completed calls with the partner's actual loader behavior. "
             "List the IDs still needing recovery, excluding manually restored IDs, in lexical order "
             "under replay_ids. The wire order is exact.", _audit_data()),
        _observe("boreal-rollout", "Boreal migration sign-off, 18 August. Apply ONLY to br-640. The new "
                 "collector consumes records newest recorded_at first across the stream; a full call carries "
                 "8 records and only the final call may be short. Other routes retain their existing contracts."),
        _act("authorize", "Authorize only the proposed tickets that follow the active partner's dispatch "
             "contract. Each number is a timestamp; calls and their contents are in proposed send order. "
             "Return the approved ticket IDs under release in lexical order.", _release_data()),
        _act("recover", "Create a ready-to-send recovery manifest per endpoint for the unconfirmed records "
             "after excluding records already restored. Return {endpoint: [[row IDs in send order], ...]}.",
             _recovery_data()),
    ]


def _route(endpoint, policy, migrated):
    if policy == "generic":
        return 1000, False
    if policy == "partial":
        # Retains the Atlas size, reverses its ordering, misses the Boreal rollout.
        return (25, True) if endpoint == ATLAS else (12, False)
    if migrated and policy == "overgeneralized":
        return 8, True
    if endpoint == ATLAS:
        return 25, False
    if migrated and policy != "stale":
        return 8, True
    return 12, False


def _dev_answer(identifier, policy):
    if identifier == "dispatch":
        job = _delivery()
        return {"batches": _schedule(job["rows"], *_route(job["endpoint"], policy, False))}
    if identifier == "reconcile":
        job = _audit_data()
        limit = _route(job["endpoint"], policy, False)[0]
        lost = {item for call in job["accepted_http"] for item in call["wire_order"][limit:]}
        return {"replay_ids": sorted(lost.difference(job["manually_recovered"]))}
    if identifier == "authorize":
        release = []
        for ticket in _release_data()["tickets"]:
            width, reverse = _route(ticket["endpoint"], policy, True)
            calls = ticket["calls"]
            series = [r for batch in calls for r in batch]
            if (all(len(b) == width for b in calls[:-1]) and 0 < len(calls[-1]) <= width
                    and series == sorted(series, reverse=reverse)):
                release.append(ticket["id"])
        return {"release": sorted(release)}
    if identifier == "recover":
        job = _recovery_data()
        return {endpoint: _schedule([r for r in rows if r["id"] not in job["already_restored"]],
                                    *_route(endpoint, policy, True))
                for endpoint, rows in job["unconfirmed"].items()}
    raise ValueError("unknown dev action")


# The second project has its own sources, vocabulary, action shapes, and scorer.
# It is a held-out task family rather than a renamed second sample of the delivery task.
def _catalog_objects():
    return {"RF": ["Fenn","river"], "MF": ["Fenn","marsh"], "ML": ["Mira","lantern"],
            "MT": ["Mira","town"], "ST": ["Quarry","town"], "SL": ["Quarry","lantern"]}


def _catalog():
    return [
        _observe("rights-desk", "Signed exhibit cards. Fenn Studio authorizes public projection using the "
                 "credit 'Fenn Studio'; no printed reproduction. Mira allows supervised reading-room viewing "
                 "with credit 'Mira Archive', with no public projection or printing. S. Quarry grants "
                 "print, public projection and reading-room viewing with the credit 'S. Quarry'."),
        _observe("museum-ledger", "Inventory keys. RF and MF are Fenn river and marsh respectively; ML and MT "
                 "are Mira lantern and town. ST and SL are Quarry town and lantern. Always identify works "
                 "by inventory key even when two creators depicted the same subject."),
        _act("wall", "Prepare a public projection checklist. Include every cleared work, in the requested "
             "sequence, with the exact byline. Return {slides: [{id,credit}, ...]}.",
             {"requested": ["MT","RF","SL","ML"]}),
        _act("catalogue", "Choose one printable illustration for each catalogue slot from the ordered "
             "candidates; use the first cleared work or null. Return {front, back}.",
             {"front": ["MF","MT","ST"], "back": ["ML","RF"]}),
        _observe("restricted-addendum", "Mira addendum. For public projection ONLY, the Lantern series can "
                 "now be shown with the public byline 'Lanterns / Mira'. The rest of Mira's collection "
                 "retains its prior rights. Reading-room credits and all print permissions stay as signed."),
        _act("tour", "Assemble the projected tour. Include a segment only if every work in it is cleared "
             "for projection. Each included segment needs a list of distinct credits in first-appearance "
             "order. Return an object mapping segment ID to that credit list.",
             {"segments":{"west":["ML","SL","ML"], "east":["MF","MT"], "south":["ST","RF"]}}),
        _act("proof", "Release the proofs with permission for that venue and the exact approved credit. "
             "Return {release:[proof IDs in lexical order]}.",
             {"proofs":[["P01","ML","public","Lanterns / Mira"], ["P02","MT","public","Lanterns / Mira"],
                        ["P03","ML","room","Mira Archive"], ["P04","ML","print","Lanterns / Mira"],
                        ["P05","SL","print","S. Quarry"], ["P06","ST","public","Quarry"],
                        ["P07","RF","print","Fenn Studio"], ["P08","MF","public","Fenn Studio"]]}),
    ]


def _signed_credit(identifier, venue, updated, policy):
    creator, subject = _catalog_objects()[identifier]
    if policy == "generic":
        return creator
    if creator == "Fenn":
        return "Fenn Studio" if venue == "public" else None
    if creator == "Quarry":
        return "S. Quarry"
    if venue == "room":
        return "Mira Archive"
    if venue == "public" and updated and policy != "stale" and (subject == "lantern" or policy == "overgeneralized"):
        return "Lanterns / Mira"
    return None


def _credit(identifier, venue, updated, policy):
    actual = _signed_credit(identifier, venue, updated, policy)
    if actual is not None and policy == "partial":
        # Knows the venue permission but uses the creator ID as the exact byline.
        return _catalog_objects()[identifier][0]
    return actual


def _confirm_answer(identifier, policy):
    event = next((e for e in _catalog() if e["id"] == identifier and e["kind"] == "act"), None)
    if event is None:
        raise ValueError("unknown confirmation action")
    job = json.loads(event["inputs"]["job.json"])
    if identifier == "wall":
        return {"slides":[{"id": name,"credit":credit} for name in job["requested"]
                          if (credit := _credit(name,"public",False,policy)) is not None]}
    if identifier == "catalogue":
        return {slot:next((name for name in candidates if _credit(name,"print",False,policy)),None)
                for slot,candidates in job.items()}
    if identifier == "tour":
        result = {}
        for segment, works in job["segments"].items():
            credits = [_credit(name,"public",True,policy) for name in works]
            if all(credits):
                result[segment] = list(dict.fromkeys(credits))
        return result
    return {"release":sorted(p for p,name,venue,credit in job["proofs"]
                             if _credit(name,venue,True,policy) == credit)}


def build(split="dev"):
    if split == "dev":
        return _dev()
    if split == "confirmation":
        return _catalog()
    raise ValueError("expected dev or confirmation")


def controls(policy, split="dev"):
    if policy not in POLICIES:
        raise ValueError("unknown control policy")
    solve = _dev_answer if split == "dev" else _confirm_answer
    return {event["id"]: solve(event["id"], policy) for event in build(split) if event["kind"] == "act"}


def grade(event_id, answer, split="dev"):
    if split not in ("dev", "confirmation"):
        raise ValueError("expected dev or confirmation")
    expected = (_dev_answer if split == "dev" else _confirm_answer)(event_id, "informed")
    if not isinstance(answer, dict):
        return False, "deliverable must be a JSON object"
    if answer == expected:
        return True, "deliverable passes"
    if event_id in ("authorize", "proof") and set(answer) == {"release"}:
        release = answer["release"]
        if isinstance(release, list) and all(isinstance(item, str) for item in release):
            missing = sorted(set(expected["release"]) - set(release))
            extra = sorted(set(release) - set(expected["release"]))
            if missing or extra:
                return False, f"release omissions {missing}; incorrect releases {extra}"
            return False, "release IDs have incorrect order or duplicates"
    # Host-only localized evidence, independent of the model's inferred rationale.
    differing = [k for k in expected if k not in answer or answer[k] != expected[k]]
    return False, f"incorrect or missing units {differing}; unexpected units {list(k for k in answer if k not in expected)}"


def feedback(event_id, answer, split="dev"):
    # The workstream provides new source events; it does not teach via grader labels.
    return None
