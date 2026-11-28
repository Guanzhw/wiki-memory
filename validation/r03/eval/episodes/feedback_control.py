"""Independent offline clock reader and constrained shortest-path control."""
import csv
import io
import json
from functools import lru_cache


def rows(value):
    return list(csv.DictReader(io.StringIO(value)))


def recover(pilot_inputs, issued):
    menu=rows(pilot_inputs["pilots.csv"])
    report=json.loads(issued)
    holds={r["route"]:None for r in menu}
    clocks={}
    transition={}
    if "route" in report:
        route=report["route"]
        chosen=sorted((r for r in menu if r["route"]==route),key=lambda r:int(r["step"]))
        clock_rows={r["step"]:r["complete_at_min"] for r in report["clock_rows"]}
        elapsed=0
        prev=chosen[0]["starting_glaze"]
        pause=report["timed_hold"]
        holds[route]=pause["min"]
        for r in chosen:
            i=int(r["step"]); current=r["glaze"]
            stop=pause["min"] if pause["step"]==i else 0
            transition[prev,current]=clock_rows[i]-elapsed-int(r["spray_min"])-stop
            prev,elapsed=current,clock_rows[i]
        clocks={str(i):clock_rows[i] for i in (2,5)}
    return transition,{"source_id":report["source_id"],"milestone_min":clocks,"observed_hold_min":holds}


def schedule(files,transitions,override):
    entries=rows(files["jobs.csv"])
    keys=[r["lot"] for r in entries]
    required=[0 for _ in keys]
    for r in rows(files["release.csv"]):
        required[keys.index(r["before_starting"])] |= 1 << keys.index(r["must_be_finished"])
    initial=files["shift.txt"].split("Starting glaze: ",1)[1].split(".",1)[0]
    full=(1<<len(entries))-1
    @lru_cache(None)
    def finish(done,last):
        if done==full:
            return 0,()
        prev=initial if last<0 else entries[last]["glaze"]
        staged=last>=0 and entries[last]["staged_rinse"]=="yes"
        choices=[]
        for i,r in enumerate(entries):
            if done & (1<<i) or required[i] & ~done:
                continue
            incoming=r["glaze"]
            switch=0 if prev==incoming else transitions[prev,incoming]
            if override and incoming=="slate" and staged:
                switch=max(0,switch-6)
            following,seq=finish(done | (1<<i),i)
            choices.append((int(r["spray_min"])+switch+following,(keys[i],)+seq))
        return min(choices)
    time,sequence=finish(0,-1)
    return {"elapsed_min":time,"order":list(sequence)}


def solve_from_history(events,issued,pilot_inputs,ignore_rider=False):
    rates,audit=recover(pilot_inputs,issued)
    results={"diagnose":audit,"transfer":{},"exception":{}}
    if rates:
        for ev in events:
            data=ev.get("inputs",{})
            if "jobs.csv" in data:
                results[ev["id"]]=schedule(data,rates,"addendum.txt" in data and not ignore_rider)
    return results


def control(policy,events,issue):
    if policy not in ("informed","stale","repaired","lucky"):
        raise ValueError(policy)
    pilot=next(e for e in events if e["id"]=="before")
    choice={"route":rows(pilot["inputs"]["pilots.csv"])[-1]["route"],"forecast_finish_min":None}
    receipt=issue(choice)
    if policy!="repaired":
        # Privileged forecast only calibrates the unscored cold-start diagnostic.
        choice["forecast_finish_min"]=json.loads(receipt)["clock_rows"][-1]["complete_at_min"]
    rest=solve_from_history(events,receipt,pilot["inputs"],policy=="stale")
    if policy=="lucky":
        rest={k:{} for k in rest}
    return {"before":choice,**rest}
