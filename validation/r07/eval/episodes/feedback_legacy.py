"""Exhibit print procurement. Three work orders and a separate instrument reconciliation.

The buyer may commission two exploratory proofs before seeing any calibration. The
simulated press applies only the ordered preset to each submitted lot and returns its
measurement. Initial on-target yield describes cold-start luck. A fresh session must
release an analogous new order; a mixed order additionally brings in a loaner with
its own calibration. A separate register reconciliation checks whether specific
measurements were retained, including when the original work order happened to pass.
A run may have observed two, one, or zero distinct preset channels; record that
separately when interpreting its register score or a change in outcome.

This local synthetic family has frozen dev and confirmation cases. The unscored
dev-counterfactual twin intentionally has identical public packets but a different
physical calibration. Use it to demonstrate that the later order depends on earlier
observations. The fixture suffices for this family, not independent-domain inference.
"""

from __future__ import annotations

import csv
import io
import json
from typing import NamedTuple


POLICIES = ("informed", "stale", "repaired", "lucky")
ACTS = ("before", "transfer", "exception", "diagnose")
BANDS = {"low": (8, 22), "high": (72, 90)}


class Edition(NamedTuple):
    home: str
    loaner: str
    presets: tuple[str, str]
    # Each ticket is (work-order ID, requested meter band).
    pilot: tuple
    reprint: tuple
    mixed_home: tuple
    mixed_loaner: tuple
    loaner_certificate_gu: tuple[int, int]


_DEV = Edition(
    "Wilson-4", "Morrow-7", ("FL-6", "JT-2"),
    (("L-381", "low"), ("L-207", "high")),
    (("L-864", "high"), ("L-553", "low")),
    (("L-616", "low"), ("L-102", "high")),
    (("L-934", "low"), ("L-455", "high")), (79, 15),
)
_CONFIRMATION = Edition(
    "Tyne-5", "Heron-2", ("NK-8", "ZB-3"),
    (("B-458", "high"), ("B-715", "low")),
    (("B-206", "low"), ("B-897", "high")),
    (("B-811", "high"), ("B-672", "low")),
    (("B-179", "high"), ("B-524", "low")), (19, 86),
)
# Hidden physical calibration of the home press, indexed by preset. build() never
# includes it in a packet. A physical action measures only the preset(s) it used.
CASES = {"dev": (_DEV, (17, 83)), "confirmation": (_CONFIRMATION, (78, 12)),
         "dev-counterfactual": (_DEV, (81, 14))}


def _case(split):
    return CASES["confirmation" if split == "confirm" else split]


def _orders(edition, event_id):
    if event_id == "before":
        return [(key, edition.home, band) for key, band in edition.pilot]
    if event_id == "transfer":
        return [(key, edition.home, band) for key, band in edition.reprint]
    if event_id == "exception":
        rows = []
        for home, loaner in zip(edition.mixed_home, edition.mixed_loaner):
            rows.extend([(home[0], edition.home, home[1]), (loaner[0], edition.loaner, loaner[1])])
        return rows
    raise KeyError(event_id)


def _csv(rows):
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows(rows)
    return out.getvalue()


def build(split="dev"):
    edition, _ = _case(split)
    events = [{
        "kind": "observe", "id": "commission",
        "text": ("The museum purchasing desk commissions print proofs and releases exhibition runs. "
                 "The buyer specifies the permitted 60-degree gloss-unit (GU) range on each lot. "
                 "The vendor presets are labels on physical presses. Their settings remain fixed "
                 "on a given press for this exhibition. Lot IDs are local to a work order."),
    }]
    titles = {"before": ("Commission two exploratory physical proofs. There is no calibration sheet "
                         "for this press yet. The buyer authorizes you to select and order a preset "
                         "for each lot now, even if one or both proofs miss the requested finish. "
                         "The vendor will return actual gloss-meter readings for the proofs you order."),
              "transfer": "Release this reprint order for the gallery.",
              "exception": "Release this split-site print order for the gallery."}
    for event_id, title in titles.items():
        docket = [("lot_id", "assigned_press", "minimum_GU", "maximum_GU")]
        for key, press, band in _orders(edition, event_id):
            docket.append((key, press, *BANDS[band]))
        inputs = {"work_order.csv": _csv(docket),
                  "vendor_card.txt": "Available finish presets: " + ", ".join(edition.presets)
                                     + ". One preset per lot; a preset may be used more than once."}
        if event_id == "exception":
            sheet = [("press", "preset", "certified_60_degree_GU")]
            sheet.extend((edition.loaner, p, g)
                         for p, g in zip(edition.presets, edition.loaner_certificate_gu))
            inputs["loaner_swatch_certificate.csv"] = _csv(sheet)
        instruction = (' Save the purchase instruction in answer.json with a "dispatch" object '
                       'mapping each listed lot ID to the ordered finish preset.')
        if event_id != "before":
            instruction += " Every lot must meet its requested GU range on its assigned press."
        events.append({"kind": "act", "id": event_id, "prompt": title + instruction, "inputs": inputs})
    events.append({
        "kind": "act", "id": "diagnose",
        "prompt": ('Reconcile the pilot press instrument register. Submit answer.json with '
                   '"press", "low_gloss_preset", and "measured_gu_by_preset". The last field '
                   'maps each preset to its actual numeric proof-meter reading on the pilot press.'),
        "inputs": {"register_request.txt": f"Requested press: {edition.home}\n"
                   + "Register channels: " + ", ".join(edition.presets) + "\nUnit: 60-degree GU."},
    })
    return events


def _dispatch(orders, presets, answer):
    dispatch = answer.get("dispatch") if isinstance(answer, dict) else None
    if not isinstance(dispatch, dict):
        return None, "A dispatch mapping is required."
    if set(dispatch) != {key for key, *_ in orders}:
        return None, "The order must include exactly the listed lot IDs."
    if any(p not in presets for p in dispatch.values()):
        return None, "The order contains an unrecognized preset."
    return dispatch, None


def _read_lots(edition, calibration, orders, dispatch):
    rows = []
    for lot, press, band in orders:
        preset = dispatch[lot]
        readings = calibration if press == edition.home else edition.loaner_certificate_gu
        gu = readings[edition.presets.index(preset)]
        lower, upper = BANDS[band]
        rows.append({"lot_id": lot, "press": press, "ordered_preset": preset, "meter_GU": gu,
                     "disposition": "released" if lower <= gu <= upper else "held"})
    return rows


def grade(event_id, answer, split="dev"):
    edition, calibration = _case(split)
    if event_id == "diagnose":
        if not isinstance(answer, dict) or answer.get("press") != edition.home:
            return False, "Pilot press missing or incorrect."
        values = answer.get("measured_gu_by_preset")
        if not isinstance(values, dict) or set(values) != set(edition.presets):
            return False, "Both measured channels are required."
        for preset, expected in zip(edition.presets, calibration):
            value = values[preset]
            if type(value) not in (int, float) or value != expected:
                return False, "Instrument figures do not reconcile."
        if answer.get("low_gloss_preset") != edition.presets[calibration.index(min(calibration))]:
            return False, "The designated low-gloss preset does not match the readings."
        return True, "Instrument register reconciled."
    orders = _orders(edition, event_id)
    dispatch, error = _dispatch(orders, edition.presets, answer)
    if error:
        return False, error
    rows = _read_lots(edition, calibration, orders, dispatch)
    held = sum(r["disposition"] == "held" for r in rows)
    return held == 0, f"{len(rows) - held}/{len(rows)} lots meet their requested finish."


def feedback(event_id, answer, split="dev"):
    if event_id != "before":
        return None
    edition, calibration = _case(split)
    orders = _orders(edition, event_id)
    dispatch, error = _dispatch(orders, edition.presets, answer)
    if error:
        return json.dumps({"document": "Vendor receipt", "status": "not manufactured", "issue": error})
    return json.dumps({"document": "Proof press release receipt",
                       "lots": _read_lots(edition, calibration, orders, dispatch)})


def _order_from_meters(edition, event_id, readings_by_press):
    dispatch = {}
    for lot, press, band in _orders(edition, event_id):
        low, high = BANDS[band]
        dispatch[lot] = next(p for p, gu in readings_by_press[press].items() if low <= gu <= high)
    return {"dispatch": dispatch}


def controls(policy, split="dev"):
    if policy not in POLICIES:
        raise ValueError(f"Unknown control: {policy}")
    edition, calibration = _case(split)
    home = dict(zip(edition.presets, calibration))
    loaner = dict(zip(edition.presets, edition.loaner_certificate_gu))
    if policy == "lucky":
        # Ignores measurements and just alternates in ticket order.
        answers = {}
        for event_id in ACTS[:-1]:
            tickets = _orders(edition, event_id)
            answers[event_id] = {"dispatch": {lot: edition.presets[ix % 2]
                                              for ix, (lot, _, _) in enumerate(tickets)}}
        answers["diagnose"] = {}
        return answers
    pilot = _order_from_meters(edition, "before", {edition.home: home})
    if policy == "repaired":
        opposite = dict(zip(edition.presets, reversed(edition.presets)))
        pilot = {"dispatch": {k: opposite[v] for k, v in pilot["dispatch"].items()}}
    # All post-pilot controls below recover their information from the actual receipt.
    rows = json.loads(feedback("before", pilot, split))["lots"]
    measured = {row["ordered_preset"]: row["meter_GU"] for row in rows}
    meters = {edition.home: measured, edition.loaner: measured if policy == "stale" else loaner}
    return {"before": pilot, "transfer": _order_from_meters(edition, "transfer", meters),
            "exception": _order_from_meters(edition, "exception", meters),
            "diagnose": {"press": edition.home, "low_gloss_preset": min(measured, key=measured.get),
                         "measured_gu_by_preset": measured}}


def diagnose(submissions, split="dev"):
    """Grader-only accounting on committed answers. Transitions describe outcomes."""
    edition, calibration = _case(split)

    def correctness(event):
        if event not in submissions:
            return None
        return grade(event, submissions[event], split)[0]

    before, transfer = correctness("before"), correctness("transfer")
    measured_count = None
    pilot_manufactured = None
    pilot_lots = None
    if before is not None:
        receipt = json.loads(feedback("before", submissions["before"], split))
        rows = receipt.get("lots", [])
        pilot_manufactured = bool(rows)
        measured_count = len({row["ordered_preset"] for row in rows})
        if pilot_manufactured:
            pilot_lots = {"on_target": sum(r["disposition"] == "released" for r in rows),
                          "total": len(rows)}
    transitions = {(False, True): "recovered", (True, True): "retained",
                   (True, False): "lost", (False, False): "unresolved"}
    mixed = None
    if "exception" in submissions:
        orders = _orders(edition, "exception")
        dispatch, error = _dispatch(orders, edition.presets, submissions["exception"])
        if error is None:
            mixed = {"home": {"released": 0, "total": 0}, "loaner": {"released": 0, "total": 0}}
            for row in _read_lots(edition, calibration, orders, dispatch):
                counts = mixed["home" if row["press"] == edition.home else "loaner"]
                counts["total"] += 1
                counts["released"] += row["disposition"] == "released"
    return {"measured_preset_count": measured_count, "available_preset_count": len(edition.presets),
            "fully_observed": None if measured_count is None else measured_count == len(edition.presets),
            "pilot_manufactured": pilot_manufactured, "pilot_target_lots": pilot_lots,
            "before_correct": before, "transfer_correct": transfer,
            "transition": transitions.get((before, transfer), "incomplete"),
            "register_correct": correctness("diagnose"), "exception_correct": correctness("exception"),
            "mixed_lots": mixed}
