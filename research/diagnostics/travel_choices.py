"""Conditional choices for 120 *public, previously released* travel slots. No model calls."""
from collections import Counter
import csv
from dataclasses import dataclass
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import sqlite3

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "frozen-base/wiki-memory/eval/episodes/travel_data"
SLOTS = ("breakfast", "lunch", "dinner", "accommodation")
PINS = {
    "dev-trip": "87d26f1ba65cf887778eb65a2c0cdfa0c5b332ad3c8cae50c075a5833cabf2b5",
    "dev-catalog": "c9eafb72b446d69cc5a2a680367650f205b9e42d96b034c73d75066b168db8ca",
    "confirmation-trip": "ff65bcc80dff6d65a36a959305b4fb4b175b0c02f286f197e96f60c387f2b204",
    "confirmation-catalog": "725a0dc99c619097ebdba205f0fd76152b705a80185e093cc740ef5c645ba25c",
}


@dataclass
class Venue:
    price: Decimal
    rating: Decimal
    cuisines: frozenset = frozenset()
    rules: frozenset = frozenset()
    room: str = ""
    capacity: int = 0


@dataclass
class Choices:
    source: str
    choices: tuple
    blocked: bool = False


def dec(x):
    return Decimal(str(x))


def between(value, lower, upper):
    return dec(lower) <= value <= dec(upper)


def near(value, anchor, margin):
    return abs(value - anchor) <= dec(margin)


def ratio(value, anchor, fraction):
    return abs(value - anchor) <= anchor * dec(fraction)


def cu(venue, required):
    return set(required.split()) <= venue.cuisines


def published(split):
    def load(name):
        info = (DATA/(name+".json")).read_bytes()
        if hashlib.sha256(info).hexdigest() != PINS[name]:
            raise ValueError("public trip/catalog changed: "+name)
        return json.loads(info, parse_float=Decimal)
    doc = load(split+"-trip")
    catalog = load(split+"-catalog")
    base = doc["base_person"]["daily_plans"]
    city = base[1]["current_city"]
    def slots(plan):
        return [{key:x[key].strip().removesuffix(", "+city) for key in SLOTS} for x in plan]
    food = {x["Name"]:Venue(dec(x["Average Cost"]), dec(x["Aggregate Rating"]),
                            frozenset(x["Cuisines"].split(", "))) for x in catalog["Restaurants"]}
    hotels = {x["NAME"]:Venue(dec(x["price"]), dec(x["review rate number"]),
                              rules=frozenset(x["house_rules"].split(" & ")), room=x["room type"],
                              capacity=x["maximum occupancy"]) for x in catalog["Accommodations"]}
    return [slots(base)] + [slots(plan) for plan in doc["answers"]], food, hotels, city


def choices(split, history=None):
    reference, food, hotels, _ = published(split)
    previous = reference if history is None else history
    b, l, d, h = SLOTS
    catalog = lambda slot: hotels if slot == h else food
    records = {(guest,day,slot):Choices("inherit",(reference[0][day-1][slot],))
               for guest in range(1,6) for day in range(1,4) for slot in SLOTS}

    def select(guest,day,slot,predicate):
        records[guest,day,slot] = Choices("filter",tuple(n for n,v in catalog(slot).items() if predicate(v)))

    def relative(guest,day,slot,earlier,prior_day,prior_slot,predicate):
        source=f"relative:{earlier}/{prior_day}/{prior_slot}"
        earlier_name=previous[earlier][prior_day-1][prior_slot]
        other=catalog(prior_slot).get(earlier_name)
        records[guest,day,slot] = (Choices(source,tuple(n for n,v in catalog(slot).items() if predicate(v,other)))
                                   if other is not None else Choices(source,(),True))

    def join(guest,day,slot,earlier):
        name=previous[earlier][day-1][slot]
        records[guest,day,slot] = (Choices(f"join:{earlier}",(name,)) if name in catalog(slot)
                                   else Choices(f"join:{earlier}",(),True))

    if split == "dev":
        select(1,1,d,lambda x:cu(x,'Bakery Tea Mexican') and between(x.price,13.8,30.2))
        select(1,1,h,lambda x:between(x.rating,3.9,4.1) and x.capacity>=2 and x.room=='Private room')
        select(1,2,b,lambda x:between(x.price,5.3,32.7) and between(x.rating,4.1,4.3))
        select(1,2,d,lambda x:cu(x,'Tea Chinese Desserts') and between(x.rating,2.9,3.3))
        select(1,2,h,lambda x:x.room=='Entire home/apt' and 'No pets' in x.rules and between(x.rating,3.7,4.3))
        select(1,3,b,lambda x:cu(x,'Cafe Seafood') and between(x.rating,3.8,4.4) and between(x.price,27.9,50.1))
        select(1,3,d,lambda x:cu(x,'Indian Italian Tea') and between(x.price,27.8,44.2))
        select(2,1,d,lambda x:cu(x,'BBQ Desserts Italian') and between(x.price,88.3,109.7))
        relative(2,1,h,1,1,h,lambda x,y:x.price<=y.price-50 and near(x.rating,y.rating,.3) and bool(x.rules&y.rules))
        relative(2,2,b,1,3,l,lambda x,y:ratio(x.price,y.price,.1) and x.rating>y.rating)
        join(2,2,d,1)
        join(2,3,b,1)
        relative(2,3,l,1,1,d,lambda x,y:x.cuisines<=y.cuisines and near(x.price,y.price,5) and near(x.rating,y.rating,1))
        select(2,3,d,lambda x:'Desserts' in x.cuisines and 'Fast Food' in x.cuisines and between(x.rating,4.1,4.3))
        relative(3,2,h,2,1,h,lambda x,y:x.room!=y.room and near(x.price,y.price,150) and x.rating>=y.rating)
        relative(4,2,l,1,2,d,lambda x,y:'Desserts' in x.cuisines and x.price<=y.price-15 and near(x.rating,y.rating,.3))
        join(4,2,d,3)
        relative(4,2,h,3,2,h,lambda x,y:x.room==y.room and ratio(x.price,y.price,.5) and near(x.rating,y.rating,.3))
        select(4,3,d,lambda x:cu(x,'Tea Cafe') and between(x.price,5,23.1))
        relative(5,1,h,4,2,h,lambda x,y:ratio(x.price,y.price,.2) and near(x.rating,y.rating,1) and x.room!=y.room)
        join(5,2,d,3)
        select(5,3,b,lambda x:cu(x,'Italian BBQ Bakery') and between(x.price,93.4,100.6))
        join(5,3,l,1)
    else:
        select(1,1,d,lambda x:cu(x,'Desserts Chinese Seafood') and between(x.price,17.6,42.4))
        select(1,1,h,lambda x:between(x.rating,3.8,4.2) and x.capacity>=2 and 'No parties' in x.rules)
        select(1,2,b,lambda x:cu(x,'Italian American') and between(x.price,77.4,106.6) and between(x.rating,2.9,3.5))
        select(1,2,l,lambda x:'French' in x.cuisines and 'Fast Food' in x.cuisines and between(x.rating,3.5,3.9) and between(x.price,68,82))
        select(1,2,h,lambda x:'No smoking' in x.rules and between(x.rating,3.9,4.1) and between(x.price,380.2,413.8))
        join(2,1,h,1)
        relative(2,2,b,1,1,d,lambda x,y:'Seafood' in x.cuisines and x.price<=y.price*dec(.8))
        select(2,2,l,lambda x:'Chinese' in x.cuisines and 'Fast Food' in x.cuisines and between(x.rating,3,3.6) and between(x.price,21.4,28.6))
        join(2,2,d,1)
        join(2,2,h,1)
        select(3,1,d,lambda x:cu(x,'Mexican Desserts Bakery') and between(x.price,82.2,107.8))
        relative(3,1,h,0,1,h,lambda x,y:x.price>=y.price*dec(1.2) and x.rating>=y.rating and x.room!=y.room and 'No visitors' in x.rules&y.rules)
        join(3,2,h,2)
        relative(3,3,b,2,2,d,lambda x,y:'BBQ' in x.cuisines and x.price>=y.price+5 and near(x.rating,y.rating,.3))
        select(4,1,d,lambda x:'Tea' in x.cuisines and between(x.rating,2.6,3) and between(x.price,46.5,53.5))
        relative(4,2,h,3,2,h,lambda x,y:x.price<=y.price-150 and x.rating<y.rating)
        select(4,3,b,lambda x:'Tea' in x.cuisines and between(x.price,88.2,95.8))
        join(5,1,d,2)
        relative(5,2,l,1,1,d,lambda x,y:x.price>=y.price+10 and 'Tea' in x.cuisines and near(x.rating,y.rating,1))
        join(5,2,d,2)
        relative(5,2,h,4,2,h,lambda x,y:x.price>=y.price+20 and x.room==y.room and x.rating>y.rating and bool(x.rules&y.rules))
        relative(5,3,b,3,3,b,lambda x,y:bool(x.cuisines&y.cuisines) and near(x.rating,y.rating,.3) and x.price<=y.price-15)
    return records


def evaluate(split, history):
    slots = choices(split, history)
    reference,_,_,_=published(split)
    details=[]
    for (guest,day,slot), options in slots.items():
        name=history[guest][day-1][slot]
        result=("blocked" if options.blocked else "pass" if name in options.choices else "fail")
        details.append(dict(guest=guest,day=day,slot=slot,source=options.source,actual=name,
                            reference=reference[guest][day-1][slot],options=len(options.choices),semantic=result))
    order_results=[]
    for guest in range(1,6):
        statuses={r["semantic"] for r in details if r["guest"]==guest}
        order_results.append("fail" if "fail" in statuses else "blocked" if "blocked" in statuses else "pass")
    c=Counter(r["semantic"] for r in details)
    orders=Counter(order_results)
    return {"ref_slots":sum(r["actual"]==r["reference"] for r in details), "local_pass":c["pass"],
            "local_fail":c["fail"], "blocked":c["blocked"], "orders_pass":orders["pass"],
            "orders_fail":orders["fail"],"orders_blocked":orders["blocked"]},details


def write_csv(path,rows):
    with path.open("w", encoding="utf-8", newline="") as f:
        w=csv.DictWriter(f,fieldnames=rows[0],lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def read_csv(path):
    with path.open(encoding="utf-8",newline="") as f:
        return list(csv.DictReader(f))


def capture(out):
    """Open only sealed R01–R04 trajectories. Save public catalog deltas, never model output."""
    deltas=[]
    expected=[]
    split="confirmation"
    reference,food,hotels,city=published(split)
    for rnd in ("r01","r02","r03","r04"):
        base=ROOT/"runs"
        decision=json.loads((ROOT/"results"/rnd/"decision.json").read_text())
        if decision["status"]!="complete":
            raise ValueError("only use a completed round")
        for arm in decision["conditions"]:
            directory=base/(rnd+"-"+arm)
            report=json.loads((directory/("incumbent.json" if arm=="incumbent" else "effective-summary.json")).read_text())
            project=report["projects"]["travel"]
            if project["fingerprint"]!={"events":"aa7e15570d8aea995f340cc0b4a94ca28ba4e3afa4ba429cb9889d6e020bc53f",
                                        "module":"ffde81c75f44f8fc97c7164992106349d3ae20a1ae5d70a68eecd4c25281ea0f",
                                        "extra_sha256":[PINS["confirmation-trip"],PINS["confirmation-catalog"]]}:
                raise ValueError("task sequence, grader or public catalog differs from audited old form")
            sealed=Path(project["origin"])/"confirmation/ledger.sqlite3"
            if hashlib.sha256(sealed.read_bytes()).hexdigest()!=project["ledger_sha256"]:
                raise ValueError("travel ledger seal mismatch")
            with sqlite3.connect("file:"+str(sealed)+"?mode=ro",uri=True) as db:
                outs=db.execute("SELECT pos,status,answer FROM outcomes WHERE project='travel' AND arm='wiki' ORDER BY pos").fetchall()
            if len(outs)!=5 or [r[0] for r in outs]!=list(range(2,7)):
                raise ValueError("incomplete travel run")
            history=[reference[0]]
            for i, (pos,status,txt) in enumerate(outs,1):
                plan=json.loads(txt)["days"]
                if status not in ("pass","wrong") or not isinstance(plan,list) or len(plan)!=3:
                    raise ValueError("no complete score for every three-day submission")
                clean=[]
                for day,item in enumerate(plan,1):
                    row={}
                    for slot in SLOTS:
                        value=item.get(slot)
                        name=value.strip().removesuffix(", "+city) if isinstance(value,str) else None
                        catalog=hotels if slot=="accommodation" else food
                        row[slot] = name if name in catalog or name=="-" else "[missing or outside catalog]"
                        if row[slot]!=reference[i][day-1][slot]:
                            deltas.append(dict(round=rnd,arm=arm,guest=i,day=day,slot=slot,public_value=row[slot]))
                    clean.append(row)
                if (clean==reference[i])!=(status=="pass"):
                    raise ValueError("published strict grade differs from normalized slots")
                history.append(clean)
            metrics,_=evaluate(split,history)
            ref_pass=sum(history[i]==reference[i] for i in range(1,6))
            if decision["conditions"][arm]["families"]["travel"]["pass"]!=ref_pass:
                raise ValueError("decision differs from source trajectory")
            expected.append(dict(round=rnd,arm=arm,ref_orders=ref_pass,**metrics,source_ledger_sha256=project["ledger_sha256"]))
    write_csv(out/"old-arm-catalog-deltas.csv",deltas)
    write_csv(out/"old-arm-sensitivity.csv",expected)


def reproduce(folder):
    """Portable replay of catalog-only changes to the published itineraries."""
    import copy
    records=read_csv(folder/"old-arm-sensitivity.csv")
    deltas=read_csv(folder/"old-arm-catalog-deltas.csv")
    seen=set()
    for rec in records:
        history=copy.deepcopy(published("confirmation")[0])
        pair=(rec["round"],rec["arm"])
        if pair in seen:
            raise ValueError("repeated arm")
        seen.add(pair)
        for delta in deltas:
            if (delta["round"],delta["arm"])==pair:
                history[int(delta["guest"])][int(delta["day"])-1][delta["slot"]]=delta["public_value"]
        metrics,_=evaluate("confirmation",history)
        ref=published("confirmation")[0]
        metrics["ref_orders"]=sum(history[i]==ref[i] for i in range(1,6))
        if any(int(rec[k])!=v for k,v in metrics.items()):
            raise ValueError("sensitivity counts differ")
    if any((r["round"],r["arm"]) not in seen for r in deltas):
        raise ValueError("orphan delta")
    return records


def reference_counts():
    out=[]
    for split in ("dev","confirmation"):
        ref,_,_,_=published(split)
        for (guest,day,slot), opts in choices(split).items():
            value=ref[guest][day-1][slot]
            if value not in opts.choices:
                raise ValueError("reference violates a local condition")
            out.append(dict(split=split,guest=guest,day=day,slot=slot,source=opts.source,
                            count=len(opts.choices),reference=value,eligible=json.dumps(opts.choices,ensure_ascii=False)))
    return out


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("derive","verify"))
    args=parser.parse_args()
    folder=Path(__file__).resolve().parent
    rows=reference_counts()
    if args.action=="derive":
        write_csv(folder/"old-reference-choices.csv",rows)
        capture(folder)
    expected=[{k:str(v) for k,v in row.items()} for row in rows]
    if read_csv(folder/"old-reference-choices.csv")!=expected:
        raise ValueError("published choice counts do not reproduce")
    print("reference-path slots:",len(rows))
    print("matched historical scenario runs:",len(reproduce(folder)))
