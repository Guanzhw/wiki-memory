"""Reconstruct the public two-trip slice from local copies of the two pinned datasets."""
import argparse
import hashlib
import json
from pathlib import Path

TRIPS_SHA = "2f955d444f6f3ad3c5da2064359ab19f8fc1f90621ff9d00723a450a009c3732"
CATALOG_SHA = "0555348b457226a7cff866a7ec1962b60105fd90bb9e5c030b9e9ec3f2aff1d0"
SELECTED = (("dev", 17, "Atlanta"), ("confirmation", 34, "Phoenix"))


def checked_lines(path, expected):
    contents = path.read_bytes()
    if hashlib.sha256(contents).hexdigest() != expected:
        raise ValueError(f"source hash mismatch: {path.name}")
    return [json.loads(line) for line in contents.splitlines()]


def pretty(value):
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def generate(trips, catalogue):
    rows = {r["id"]: r for r in checked_lines(trips, TRIPS_SHA)}
    master = checked_lines(catalogue, CATALOG_SHA)
    files = {}
    for split, trip_id, city in SELECTED:
        trip = rows[trip_id]
        assert trip["base_person"]["daily_plans"][1]["current_city"] == city
        files[f"{split}-trip.json"] = pretty(trip)
        venues = {}
        for kind in ("Restaurants", "Accommodations"):
            found = {}
            for itinerary in master:
                for entry in itinerary.get(f"{kind} in {city}", []):
                    name = entry["Name"] if kind == "Restaurants" else entry["NAME"]
                    if name in found and found[name] != entry:
                        raise ValueError(f"non-unique catalog entry for {name} in {city}")
                    found[name] = entry
            if not found:
                raise ValueError("city absent from independent catalog")
            venues[kind] = [found[name] for name in sorted(found)]
        files[f"{split}-catalog.json"] = pretty(venues)
    return files


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trips", type=Path)
    parser.add_argument("catalogue", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    for filename, text in generate(args.trips, args.catalogue).items():
        (args.output / filename).write_text(text, encoding="utf-8")
