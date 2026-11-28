"""Offline control. Interpolate directly from the two public reference pulses using exact rational arithmetic."""
import csv
import io
import json
from fractions import Fraction

def rows(text):
    return list(csv.DictReader(io.StringIO(text)))


def recover(pilot_inputs,issued):
    report=json.loads(issued)
    # Station roster belongs to the public commissioning guide.
    roster=pilot_inputs["timing_manual.txt"].rsplit("Stations: ",1)[1].rstrip(".").split(", ")
    delays=dict.fromkeys(roster)
    end={}
    points={}
    if "inspection" in report:
        ref={r["pulse"]:int(r["master_sec"]) for r in rows(pilot_inputs["survey_menu.csv"]) if r["plan"]==report["plan"]}
        for item in report["observations"]:
            name=item["station"]
            points.setdefault(name,[]).append((item["counter"],ref[item["pulse"]]))
            if name=="Reed": end[item["pulse"]]=item["counter"]
        test=report["inspection"]
        delays[test["station"]]=test["queue_ms"]
    return points,{"source_id":report["source_id"],"inspected_delay_ms":delays,"reed":end}


def public_classification(inputs,points,ignore_supplement=False):
    marks={}
    for row in rows(inputs["punches.csv"]):
        if row["decision"]!="kept": continue
        (x,t),(y,u)=points[row["station"]]
        timestamp=t+Fraction((int(row["counter"])-x)*(u-t),y-x)
        assert timestamp.denominator==1
        marks.setdefault(row["bib"],{})[row["crossing"]]=int(timestamp)
    totals={key:r["finish"]-r["launch"] for key,r in marks.items()}
    for case in rows(inputs["jury.csv"]):
        if case["ruling"]=="confirmed": totals[case["bib"]]+=int(case["seconds"])
    if "supplement.txt" in inputs and not ignore_supplement:
        for entrant in rows(inputs["lock_permissions.csv"]):
            bib=entrant["bib"]
            if entrant["class"]=="adult" and entrant["permit"]=="signed":
                interval=marks[bib]["lock_out"]-marks[bib]["lock_in"]
                if interval>12: totals[bib]-=interval-12
    ordered=sorted(totals.values())
    return {"classification":{bib:{"rank":ordered.index(score)+1,"net_sec":score} for bib,score in totals.items()}}


def solve_from_history(events,issued,pilot_inputs,ignore_rider=False):
    points,source=recover(pilot_inputs,issued)
    result={"diagnose":source,"transfer":{},"exception":{}}
    if points:
        for event in events:
            if "punches.csv" in event.get("inputs",{}):
                result[event["id"]]=public_classification(event["inputs"],points,ignore_rider)
    return result


def control(policy,events,issue):
    if policy not in ("informed","stale","repaired","lucky"): raise ValueError(policy)
    pilot=next(e for e in events if e["id"]=="before")
    purchase={"plan":rows(pilot["inputs"]["survey_menu.csv"])[-1]["plan"],"predicted_finish_counter":None}
    issued=issue(purchase)
    out=solve_from_history(events,issued,pilot["inputs"],policy=="stale")
    if policy!="repaired": purchase["predicted_finish_counter"]=out["diagnose"]["reed"]["trail"]
    if policy=="lucky": out={key:{} for key in out}
    return {"before":purchase,**out}
