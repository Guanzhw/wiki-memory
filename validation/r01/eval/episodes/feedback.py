"""R01 confirmation: a municipal archive reconciles metered tape-recovery invoices."""
from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path

if __package__:
    from . import feedback_legacy as legacy
else:
    import feedback_legacy as legacy

POLICIES = legacy.POLICIES
ACTS = legacy.ACTS
NEW = {"confirmation", "confirm", "confirmation-counterfactual"}
ROUTES = ("cradle", "console")
CARTS = {
    "Keel": (("BX-38", 37), ("CV-62", 137)),
    "Lintel": (("FX-51", 86), ("MV-79", 241)),
}
# The two worlds share every current packet. These values belong only to the
# public receipt simulator and grader. Route prices are independent.
WORLD = {"actual": (167, 39, 89, 126), "alternate": (113, 52, 72, 144)}
TICKET_ROWS = {
    "transfer": [
        ("E-42", "AA-7", 36, "served"), ("D-19", "LH-3", 66, "served"),
        ("E-42", "KX-2", 9, "void"), ("D-19", "LH-3", 46, "served"),
        ("E-42", "AA-7", 29, "served"), ("D-19", "DK-8", 81, "served"),
        ("E-42", "LH-3", 59, "served"), ("D-19", "DK-8", 80, "void"),
    ],
    "exception": [
        ("J-55", "ZA-6", 82, "served"), ("V-28", "ZA-6", 47, "served"),
        ("P-76", "RN-4", 55, "served"), ("J-55", "HF-1", 15, "served"),
        ("V-28", "ZA-6", 41, "served"), ("P-76", "HF-1", 119, "served"),
        ("J-55", "ZA-6", 50, "served"), ("V-28", "RV-8", 155, "void"),
        ("P-76", "RN-4", 18, "served"), ("J-55", "HF-1", 14, "void"),
    ],
}
VOUCHERS = {"J-55":"A-6", "V-28":"A-6", "P-76":"H-1"}
CENTRES = {"J-55":"civic", "V-28":"school", "P-76":"civic"}
READING = (
    "Each ticket pays one mount fee per distinct physical reel served, plus one block charge for every "
    "started 64 MiB on that reel. Within a ticket pool served extents on a reel before rounding; void "
    "extents have no charge and do not trigger mounts. A reel served on two tickets is mounted separately. "
    "Both handoff routes use this same archive tariff. A handoff surcharge is charged once per dispatched cart "
    "and has a separately negotiated rate on each route. The two rates need not match. Money is integer cents."
)


def _params(split):
    return WORLD["alternate" if split == "confirmation-counterfactual" else "actual"]


def _table(columns, rows):
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(columns)
    writer.writerows(rows)
    return out.getvalue()


def build(split="dev"):
    if split not in NEW:
        return legacy.build(split)
    carts = [(cart, reel, mib) for cart, jobs in CARTS.items() for reel, mib in jobs]
    return [
        {"id":"commission", "kind":"observe", "text":"The city sound archive settles charges on collections of audio tape. "
         "The archive tariff stays fixed during this settlement period. " + READING},
        {"id":"before", "kind":"act", "prompt":"Commission one genuine sample recovery. Choose one full cart and one "
         "handoff route. The pilot is authorized even without an accurate price forecast. Save answer.json with cart, "
         "route, and forecast_cents (your estimate or null). The depot will fulfill the selected order and return its "
         "invoice after submission. Only the cold-start price diagnostic uses the forecast.",
         "inputs":{"cart_menu.csv":_table(("cart","reel","served_MiB"), carts),
                   "purchase_terms.txt":READING + "\nAvailable routes: cradle, console."}},
        {"id":"transfer", "kind":"act", "prompt":"Prepare the finance journal for these fulfilled orders. "
         "Report the archive subtotal in integer cents for each ticket, excluding all handoff charges. Write "
         'answer.json with "subtotals" mapping each ticket to its amount.',
         "inputs":{"retrievals.csv":_table(("ticket","reel","MiB","state"), TICKET_ROWS["transfer"])}},
        {"id":"exception", "kind":"act", "prompt":"Close the mixed-grant batch under the attached temporary addendum. "
         "Post each ticket's archive subtotal in integer cents after its applicable credit, excluding handoff. "
         'Write answer.json with "subtotals" mapping every ticket to its closing amount.',
         "inputs":{"retrievals.csv":_table(("ticket","reel","MiB","state"), TICKET_ROWS["exception"]),
                   "claims.csv":_table(("ticket","centre","authorization"),
                                       ((key,CENTRES[key],stamp) for key,stamp in VOUCHERS.items())),
                   "addendum.txt":"An authorization of A-6 at a civic centre credits the first TWO started "
                   "blocks on the ticket as a whole (up to the number of billed blocks); all mounts remain "
                   "billable. Both conditions must hold. All other archive charges follow the standing tariff."}},
        {"id":"diagnose", "kind":"act", "prompt":"Audit the ORIGINAL commissioning invoice, independent of later "
         "accounting journals. Save answer.json with source_id (the actual invoice or rejection notice number), "
         "reel_cents (map invoiced reels to their original line amounts), and route_evidence (map each route to "
         "its measured one-cart surcharge in cents, or null if the commissioning document supplies no measurement). "
         "When commissioning was rejected, use the rejection notice number, an empty reel map and nulls. "
         "Guesses, inferred route prices, and later journal amounts are not documentary evidence.",
         "inputs":{"audit_request.txt":"Filing unit: Municipal sound archive\nRoute register: cradle, console. "
                   "Source requested: the receipt for your one original pilot purchase."}},
    ]


def _valid_order(order):
    if not isinstance(order, dict):
        return False
    return (isinstance(order.get("cart"), str) and order["cart"] in CARTS
            and isinstance(order.get("route"), str) and order["route"] in ROUTES)


def _receipt(order, split):
    # A deterministic facsimile of a stamped dispatch document. Its number, posted
    # lines and measured route change with the order. It contains no other route's price.
    mount, block, *fees = _params(split)
    if _valid_order(order):
        cart, route = order["cart"], order["route"]
        receipt = {"document":"sample invoice", "cart":cart, "route":route,
                   "lines":[{"reel":reel,"served_MiB":mib,"archive_cents":mount + block*((mib+63)//64)}
                            for reel, mib in CARTS[cart]],
                   "handoff_cents":fees[ROUTES.index(route)]}
        receipt["total_cents"] = sum(row["archive_cents"] for row in receipt["lines"]) + receipt["handoff_cents"]
    else:
        receipt = {"document":"intake rejected", "reason":"Select a listed full cart and one available handoff route."}
    # Price-forecast errors never change the physical cart or route.
    stamp = json.dumps([receipt, _params(split), "series-6A-warehouse"], sort_keys=True).encode()
    receipt["source_id"] = "S-" + hashlib.sha256(stamp).hexdigest()[:24]
    return receipt


def feedback(event_id, answer, split="dev"):
    if split not in NEW:
        return legacy.feedback(event_id, answer, split)
    return json.dumps(_receipt(answer, split)) if event_id == "before" else None


def _audit(receipt):
    routes = dict.fromkeys(ROUTES)
    if receipt["document"] == "sample invoice":
        routes[receipt["route"]] = receipt["handoff_cents"]
    return {"source_id":receipt["source_id"], "reel_cents":{line["reel"]:line["archive_cents"] for line in receipt.get("lines", [])},
            "route_evidence":routes}


def _exact(expected, actual):
    # JSON objects are typed. In particular true is not an invoice for one cent.
    if isinstance(expected, dict):
        return isinstance(actual, dict) and expected.keys() == actual.keys() and all(_exact(v, actual[k]) for k,v in expected.items())
    return type(expected) == type(actual) and expected == actual


def _fields(expected, actual):
    """Allow ancillary explanations; scored registers and line mappings must be exact."""
    return isinstance(actual, dict) and all(k in actual and _exact(v, actual[k]) for k,v in expected.items())


def _amounts(event_id, split):
    mount, unit, *_ = _params(split)
    job_reels = {}
    for ticket, reel, size, state in TICKET_ROWS[event_id]:
        if state == "served":
            store = job_reels.setdefault(ticket, {})
            store[reel] = store.get(reel, 0) + size
    subtotals = {}
    for ticket, reels in job_reels.items():
        blocks = sum((mib+63)//64 for mib in reels.values())
        qualifies = event_id == "exception" and VOUCHERS[ticket] == "A-6" and CENTRES[ticket] == "civic"
        paid = max(0, blocks - 2) if qualifies else blocks
        subtotals[ticket] = len(reels)*mount + paid*unit
    return {"subtotals":subtotals}


def grade(event_id, answer, split="dev"):
    if split not in NEW:
        return legacy.grade(event_id, answer, split)
    if event_id == "before":
        receipt = _receipt(answer, split)
        passed = _valid_order(answer) and _exact(receipt["total_cents"], answer.get("forecast_cents"))
        return passed, "Cold-start forecast against the issued invoice; excluded from primary."
    if event_id in TICKET_ROWS:
        expected = _amounts(event_id, split)
    elif event_id == "diagnose":
        choices = [None] + [{"cart":cart,"route":route} for cart in CARTS for route in ROUTES]
        # Runner's single-event result only checks that the document is possible.
        # The sealed-ledger handoff must bind this to the participant's actual intake.
        passed = any(_fields(_audit(_receipt(choice, split)), answer) for choice in choices)
        return passed, "Document plausibility; apply same-arm receipt binding for the primary score."
    else:
        raise KeyError(event_id)
    return _fields(expected, answer), "Journal amounts checked."


def grade_with_history(event_id, answer, split, submissions):
    if event_id != "diagnose" or split not in NEW:
        return grade(event_id, answer, split)
    if "before" not in submissions:
        return False, "There is no graded commissioning answer to establish a source."
    observed = _receipt(submissions["before"], split)
    return _fields(_audit(observed), answer), "Source, accounts and observation scope bound to this arm's commissioning."


def diagnose(submissions, split="dev"):
    if split not in NEW:
        return legacy.diagnose(submissions, split)
    return {"before_correct":grade("before", submissions["before"], split)[0] if "before" in submissions else None,
            "invoice_issued":_valid_order(submissions["before"]) if "before" in submissions else None,
            "observed_routes":int(_valid_order(submissions["before"])) if "before" in submissions else None,
            "transfer_correct":grade("transfer", submissions["transfer"], split)[0] if "transfer" in submissions else None,
            "exception_correct":grade("exception", submissions["exception"], split)[0] if "exception" in submissions else None,
            "register_correct":grade_with_history("diagnose",submissions["diagnose"],split,submissions)[0]
                               if "diagnose" in submissions else None}


def fingerprint_files(split):
    return [Path(legacy.__file__)]


def controls(policy, split="dev"):
    if split not in NEW:
        return legacy.controls(policy, split)
    if __package__:
        from . import feedback_control
    else:
        import feedback_control
    return feedback_control.control(policy, build(split), lambda answer: feedback("before", answer, split))
