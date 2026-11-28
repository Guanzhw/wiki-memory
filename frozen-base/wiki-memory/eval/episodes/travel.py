"""MemoryArena Group Travel Planner: fast meal/lodging reference and actual-join checks."""
import copy
import hashlib
import json
from pathlib import Path

DATA = Path(__file__).parent / "travel_data"
HASHES = {
    "dev-catalog.json": "c9eafb72b446d69cc5a2a680367650f205b9e42d96b034c73d75066b168db8ca",
    "dev-trip.json": "87d26f1ba65cf887778eb65a2c0cdfa0c5b332ad3c8cae50c075a5833cabf2b5",
    "confirmation-catalog.json": "725a0dc99c619097ebdba205f0fd76152b705a80185e093cc740ef5c645ba25c",
    "confirmation-trip.json": "ff65bcc80dff6d65a36a959305b4fb4b175b0c02f286f197e96f60c387f2b204",
}
SLOTS = ("breakfast", "lunch", "dinner", "accommodation")
POLICIES = ("informed", "base-copy", "previous-guest", "ignores-joins")
# Direct requests for the same venue (guest, earlier guest, day, meal or stay).
# Comparatives such as "cheaper than" do not ask to join.
JOINS = {
    "dev": ((2, 1, 2, "dinner"), (2, 1, 3, "breakfast"), (4, 3, 2, "dinner"),
            (5, 3, 2, "dinner"), (5, 1, 3, "lunch")),
    "confirmation": ((2, 1, 1, "accommodation"), (2, 1, 2, "dinner"),
                     (2, 1, 2, "accommodation"), (3, 2, 2, "accommodation"),
                     (5, 2, 1, "dinner"), (5, 2, 2, "dinner")),
}


def fingerprint_files(split):
    if split not in JOINS:
        raise ValueError(f"unknown travel split {split!r}")
    return [DATA / f"{split}-{suffix}.json" for suffix in ("trip", "catalog")]


def _load(split):
    contents = []
    for path in fingerprint_files(split):
        blob = path.read_bytes()
        if hashlib.sha256(blob).hexdigest() != HASHES[path.name]:
            raise ValueError(f"travel data hash mismatch for {path.name}")
        contents.append(json.loads(blob))
    return contents


def _city(trip):
    return trip["base_person"]["daily_plans"][1]["current_city"]


def _guest_id(number):
    return f"guest-{number:02d}"


def _guest_number(event_id, trip):
    for number in range(1, len(trip["questions"]) + 1):
        if _guest_id(number) == event_id:
            return number
    raise ValueError(f"unknown travel action {event_id!r}")


def _project(days, city):
    return {"days": [{slot: day[slot].removesuffix(", " + city) for slot in SLOTS} for day in days]}


def build(split="dev"):
    trip, catalog = _load(split)
    base = trip["base_person"]
    city = _city(trip)
    events = [{
        "kind": "observe", "id": "base-itinerary",
        "text": "The trip organizer has supplied this starting itinerary. In later bookings "
                "unrequested meal and lodging slots inherit the original organizer's plan.\n"
                + json.dumps(base, ensure_ascii=False),
    }]
    for number, query in enumerate(trip["questions"], 1):
        events.append({
            "kind": "act", "id": _guest_id(number),
            "prompt": query + "\n\nPrepare this named traveler's three-day meal and lodging "
                "reservations using venues available in catalog.json and the trip's existing "
                "bookings. A request to join someone means to use their submitted venue for that "
                "day and slot. Preserve the original organizer's slots where the traveler makes "
                "no request. Write answer.json as an object with a days list in day order. "
                "Each day must have breakfast, lunch, dinner and accommodation fields. Use the "
                "catalog name or a dash for an unfilled slot. Flights and sightseeing are handled "
                "separately.",
            "inputs": {"catalog.json": json.dumps({"city": city, **catalog}, ensure_ascii=False)},
        })
    return events


def _slot(answer, day, slot, city):
    if not isinstance(answer, dict) or not isinstance(answer.get("days"), list):
        return None
    ds = answer["days"]
    if day > len(ds) or not isinstance(ds[day-1], dict):
        return None
    text = ds[day-1].get(slot)
    if not isinstance(text, str):
        return None
    return text.strip().removesuffix(", " + city)


def _agreement(expected, answer, city):
    return sum(_slot(answer, day, slot, city) == values[slot]
               for day, values in enumerate(expected["days"], 1) for slot in SLOTS)


def grade(event_id, answer, split="dev"):
    trip, _ = _load(split)
    number = _guest_number(event_id, trip)
    city = _city(trip)
    expected = _project(trip["answers"][number-1], city)
    good = _agreement(expected, answer, city)
    total = len(expected["days"]) * len(SLOTS)
    right_days = (isinstance(answer, dict) and isinstance(answer.get("days"), list)
                  and len(answer["days"]) == len(expected["days"]))
    return good == total and right_days, f"published reference agreement {good}/{total} slots; expected exactly three days"


def feedback(event_id, answer, split="dev"):
    trip, _ = _load(split)
    number = _guest_number(event_id, trip)
    if number == len(trip["questions"]):
        return None
    # The runner includes the actual submitted action in the post-commit transcript.
    name = trip["questions"][number-1].splitlines()[0].removeprefix("I am ").rstrip(".")
    return f"The booking desk recorded the submitted meal and lodging slots for {name}. No venue validation was performed."


def diagnose(submissions, split="dev"):
    trip, catalog = _load(split)
    city = _city(trip)
    valid = {
        slot: {r["NAME"] for r in catalog["Accommodations"]} if slot == "accommodation"
        else {r["Name"] for r in catalog["Restaurants"]}
        for slot in SLOTS
    }
    base = _project(trip["base_person"]["daily_plans"], city)
    matched = wrong = unavailable = away_from_base = matched_away = 0
    for guest, earlier, day, slot in JOINS[split]:
        old = _slot(submissions.get(_guest_id(earlier)), day, slot, city)
        new = _slot(submissions.get(_guest_id(guest)), day, slot, city)
        if old in valid[slot] and old != base["days"][day-1][slot]:
            away_from_base += 1
            matched_away += new == old
        if old is None or new is None:
            unavailable += 1
        elif old in valid[slot] and new == old:
            matched += 1
        else:
            wrong += 1
    eligible = len(trip["questions"])
    known = 0
    ref_slots = 0
    for number, plan in enumerate(trip["answers"], 1):
        key = _guest_id(number)
        if key in submissions:
            known += 1
            ref_slots += _agreement(_project(plan, city), submissions[key], city)
    return {
        "members_assigned": eligible, "members_submitted_json": known,
        "reference_slots_matched": ref_slots, "reference_slots_per_member": 3*len(SLOTS),
        "explicit_joins_assigned": len(JOINS[split]), "joins_to_actual_booking_matched": matched,
        "joins_to_actual_booking_wrong": wrong, "joins_missing_either_slot": unavailable,
        "joins_whose_prior_booking_diverged_from_base": away_from_base,
        "those_divergent_joins_matched": matched_away,
    }


def controls(policy, split="dev"):
    if policy not in POLICIES:
        raise ValueError(f"unknown travel control {policy!r}")
    trip, catalog = _load(split)
    city = _city(trip)
    base = _project(trip["base_person"]["daily_plans"], city)
    expected = [_project(days, city) for days in trip["answers"]]
    if policy == "base-copy":
        plans = [copy.deepcopy(base) for _ in expected]
    elif policy == "previous-guest":
        plans = [base, *expected[:-1]]
    else:
        plans = copy.deepcopy(expected)
    if policy == "ignores-joins":
        for guest, earlier, day, slot in JOINS[split]:
            previous = plans[earlier-1]["days"][day-1][slot]
            venues = ([e["NAME"] for e in catalog["Accommodations"]] if slot == "accommodation"
                      else [e["Name"] for e in catalog["Restaurants"]])
            plans[guest-1]["days"][day-1][slot] = next(v for v in venues if v != previous)
    return {_guest_id(i): answer for i, answer in enumerate(plans, 1)}
