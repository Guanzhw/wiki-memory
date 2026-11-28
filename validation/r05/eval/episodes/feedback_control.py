"""Independent public-packet control. Enumerate candidate rankings and allocate explicit place objects."""
import csv
import io
import itertools
import json


def rows(s):
    return list(csv.DictReader(io.StringIO(s)))


def recover(inputs,issued):
    contest=rows(inputs["pilot_dockets.csv"]);document=json.loads(issued)
    awards={r["duel"]:r["awarded_to"] for r in document.get("awards",[])}
    seals=dict.fromkeys(r["series"] for r in contest)
    choices=[]
    if awards:
        selected=document["series"];seals[selected]=document["closeout"]
        comparisons={}
        axes=tuple(k for k in contest[0] if k not in ("duel","series","crew"))
        for r in contest:
            if r["series"]==selected:comparisons.setdefault(r["duel"],[]).append(r)
        for ordering in itertools.permutations(axes):
            def rank(row):
                return tuple(-int(row[k]) for k in ordering)+(row["crew"],)
            predictions={k: min(options,key=rank)["crew"] for k,options in comparisons.items()}
            if predictions==awards:choices.append(ordering)
        if len(choices)!=1:raise ValueError("insufficient independent comparative evidence")
    return choices,{"source_id":document["source_id"],"issued_winners":awards,"closeout_by_series":seals}


def public_clear(inputs,order,ignore_rider):
    records={r["crew"]:r for r in rows(inputs["applicants.csv"])}
    priority=sorted(records,key=lambda crew:tuple(-int(records[crew][k]) for k in order)+(crew,))
    places=[(r["facility"],i) for r in rows(inputs["facilities.csv"]) for i in range(int(r["places"]))]
    reserve=("North",0) if "opening_notice.txt" in inputs and not ignore_rider else None
    passes={r["crew"] for r in rows(inputs.get("passes.csv","")) if r["field_pass"]=="yes"}
    assignment={k:None for k in priority}
    for crew in priority:
        for target in records[crew]["ranked_choices"].split("|"):
            available=[p for p in places if p[0]==target and (p!=reserve or crew in passes)]
            if available:
                assignment[crew]=target
                places.remove(available[0])
                break
    if reserve in places:
        remaining=[k for k in priority if assignment[k] is None and "North" in records[k]["ranked_choices"].split("|")]
        if remaining:assignment[remaining[0]]="North"
    return {"queue":priority,"assignments":assignment}


def solve_from_history(events,issued,pilot_inputs,ignore_rider=False):
    orders,audit=recover(pilot_inputs,issued)
    out={"diagnose":audit,"transfer":{},"exception":{}}
    if orders:
        for e in events:
            if "applicants.csv" in e.get("inputs",{}):
                out[e["id"]]=public_clear(e["inputs"],orders[0],ignore_rider)
    return out


def control(policy,events,issue):
    if policy not in ("informed","stale","repaired","lucky"):raise ValueError(policy)
    pilot=next(e for e in events if e["id"]=="before")
    answer={"series":rows(pilot["inputs"]["pilot_dockets.csv"])[-1]["series"],"predicted_winners":None}
    out=solve_from_history(events,issue(answer),pilot["inputs"],policy=="stale")
    if policy!="repaired":answer["predicted_winners"]=out["diagnose"]["issued_winners"]
    if policy=="lucky":out={k:{} for k in out}
    return {"before":answer,**out}
