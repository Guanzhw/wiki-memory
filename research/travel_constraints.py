"""Score the two public travel forms against their stated constraints and actual bookings."""
from typing import NamedTuple
from decimal import Decimal

from validation.r07.eval.episodes import travel

VERSION = "travel-constraints/1"
SLOTS = travel.SLOTS


def D(value):
    # Published prices and ratings are decimal numbers; 3.7 - 3.4 is exactly 0.3.
    return Decimal(str(value))


class Venue(NamedTuple):
    cost: Decimal
    stars: Decimal
    traits: set
    room: str | None = None
    capacity: int | None = None


def properties(row):
    if "Name" in row:
        return Venue(D(row["Average Cost"]), D(row["Aggregate Rating"]), set(row["Cuisines"].split(", ")))
    return Venue(D(row["price"]), D(row["review rate number"]), set(row["house_rules"].split(" & ")),
            row["room type"], row["maximum occupancy"])


def rules(split, bookings):
    """Keys are (guest, day, slot). Unrequested slots inherit the organizer's itinerary."""
    def fixed(tags=(), price=None, rating=None, room=None, occupancy=None):
        def matches(candidate):
            cost, stars, traits, room_type, capacity = candidate
            return (set(tags) <= traits and (price is None or D(price[0]) <= cost <= D(price[1]))
                    and (rating is None or D(rating[0]) <= stars <= D(rating[1]))
                    and (room is None or room_type == room)
                    and (occupancy is None or capacity >= occupancy))
        return matches

    def compare(previous, test):
        def matches(candidate):
            reference = bookings.get(previous)
            return reference is not None and test(candidate, reference)
        return matches

    if split == "confirmation":
        return {
            (1,1,"dinner"): fixed(("Desserts","Chinese","Seafood"),(17.6,42.4)),
            (1,1,"accommodation"): fixed(("No parties",),rating=(3.8,4.2),occupancy=2),
            (1,2,"breakfast"): fixed(("Italian","American"),(77.4,106.6),(2.9,3.5)),
            (1,2,"lunch"): fixed(("French","Fast Food"),(68,82),(3.5,3.9)),
            (1,2,"accommodation"): fixed(("No smoking",),(380.2,413.8),(3.9,4.1)),
            (2,2,"breakfast"): compare((1,1,"dinner"),lambda venue,prior: "Seafood" in venue.traits and venue.cost<=prior.cost*D(.80)),
            (2,2,"lunch"): fixed(("Chinese","Fast Food"),(21.4,28.6),(3,3.6)),
            (3,1,"dinner"): fixed(("Mexican","Desserts","Bakery"),(82.2,107.8)),
            (3,1,"accommodation"): compare((0,1,"accommodation"),lambda venue,prior: venue.cost>=prior.cost*D(1.2)
                and venue.stars>=prior.stars and venue.room!=prior.room and "No visitors" in venue.traits&prior.traits),
            (3,3,"breakfast"): compare((2,2,"dinner"),lambda venue,prior: "BBQ" in venue.traits
                and venue.cost>=prior.cost+5 and abs(venue.stars-prior.stars)<=D(.3)),
            (4,1,"dinner"): fixed(("Tea",),(46.5,53.5),(2.6,3)),
            (4,2,"accommodation"): compare((3,2,"accommodation"),lambda venue,prior: venue.cost<=prior.cost-150 and venue.stars<prior.stars),
            (4,3,"breakfast"): fixed(("Tea",),(88.2,95.8)),
            (5,2,"lunch"): compare((1,1,"dinner"),lambda venue,prior: venue.cost>=prior.cost+10
                and "Tea" in venue.traits and abs(venue.stars-prior.stars)<=1),
            (5,2,"accommodation"): compare((4,2,"accommodation"),lambda venue,prior: venue.cost>=prior.cost+20
                and venue.room==prior.room and venue.stars>prior.stars and bool(venue.traits&prior.traits)),
            (5,3,"breakfast"): compare((3,3,"breakfast"),lambda venue,prior: bool(venue.traits&prior.traits)
                and abs(venue.stars-prior.stars)<=D(.3) and venue.cost<=prior.cost-15),
        }
    return {
        (1,1,"dinner"): fixed(("Bakery","Tea","Mexican"),(13.8,30.2)),
        (1,1,"accommodation"): fixed(rating=(3.9,4.1),room="Private room",occupancy=2),
        (1,2,"breakfast"): fixed(price=(5.3,32.7),rating=(4.1,4.3)),
        (1,2,"dinner"): fixed(("Tea","Chinese","Desserts"),rating=(2.9,3.3)),
        (1,2,"accommodation"): fixed(("No pets",),rating=(3.7,4.3),room="Entire home/apt"),
        (1,3,"breakfast"): fixed(("Cafe","Seafood"),(27.9,50.1),(3.8,4.4)),
        (1,3,"dinner"): fixed(("Indian","Italian","Tea"),(27.8,44.2)),
        (2,1,"dinner"): fixed(("BBQ","Desserts","Italian"),(88.3,109.7)),
        (2,1,"accommodation"): compare((1,1,"accommodation"),lambda venue,prior: venue.cost<=prior.cost-50
            and abs(venue.stars-prior.stars)<=D(.3) and bool(venue.traits&prior.traits)),
        (2,2,"breakfast"): compare((1,3,"lunch"),lambda venue,prior: abs(venue.cost-prior.cost)<=prior.cost*D(.1) and venue.stars>prior.stars),
        (2,3,"lunch"): compare((1,1,"dinner"),lambda venue,prior: venue.traits<=prior.traits and abs(venue.cost-prior.cost)<=5 and abs(venue.stars-prior.stars)<=1),
        (2,3,"dinner"): fixed(("Desserts","Fast Food"),rating=(4.1,4.3)),
        (3,2,"accommodation"): compare((2,1,"accommodation"),lambda venue,prior: venue.room!=prior.room
            and abs(venue.cost-prior.cost)<=150 and venue.stars>=prior.stars),
        (4,2,"lunch"): compare((1,2,"dinner"),lambda venue,prior: "Desserts" in venue.traits and venue.cost<=prior.cost-15
            and abs(venue.stars-prior.stars)<=D(.3)),
        (4,2,"accommodation"): compare((3,2,"accommodation"),lambda venue,prior: venue.room==prior.room
            and abs(venue.cost-prior.cost)<=prior.cost*D(.5) and abs(venue.stars-prior.stars)<=D(.3)),
        (4,3,"dinner"): fixed(("Tea","Cafe"),(5,23.1)),
        (5,1,"accommodation"): compare((4,2,"accommodation"),lambda venue,prior: abs(venue.cost-prior.cost)<=prior.cost*D(.2)
            and abs(venue.stars-prior.stars)<=1 and venue.room!=prior.room),
        (5,3,"breakfast"): fixed(("Italian","BBQ","Bakery"),(93.4,100.6)),
    }


def score(submitted, split):
    trip, catalog = travel._load(split)
    city = travel._city(trip)
    organizer = travel._project(trip["base_person"]["daily_plans"], city)
    datasets = {
        "meal": {r["Name"]:properties(r) for r in catalog["Restaurants"]},
        "stay": {r["NAME"]:properties(r) for r in catalog["Accommodations"]},
    }
    bookings, names = {}, {}
    predicates = rules(split, bookings)
    joins = {(guest,day,slot):(other,day,slot) for guest,other,day,slot in travel.JOINS[split]}
    grades = {}
    for number in range(len(trip["questions"])+1):
        event = f"guest-{number:02d}"
        answer = organizer if number==0 else submitted.get(event)
        invalid = []
        for day in range(1,4):
            for slot in SLOTS:
                key = (number,day,slot)
                name = travel._slot(answer,day,slot,city)
                venue = datasets["stay" if slot=="accommodation" else "meal"].get(name)
                names[key], bookings[key] = name, venue
                if number == 0:
                    continue
                if key in joins:
                    valid = venue is not None and names[joins[key]] == name
                elif key in predicates:
                    valid = venue is not None and predicates[key](venue)
                else:
                    valid = name == names[0,day,slot]
                if not valid:
                    invalid.append(f"day{day}.{slot}")
        if number:
            status = "missing" if event not in submitted else "wrong"
            if isinstance(answer,dict) and isinstance(answer.get("days"),list) and len(answer["days"])==3 and not invalid:
                status = "pass"
            grades[event] = {"status":status, "invalid_slots":invalid}
    return {"version":VERSION,"split":split,"grades":grades}
