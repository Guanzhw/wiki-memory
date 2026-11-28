"""R05 confirmation: recover a co-op allocation order from trial ballots and clear two bookings."""
import csv
import hashlib
import io
import itertools
import json
from pathlib import Path
if __package__:
    from . import feedback_legacy as legacy
else:
    import feedback_legacy as legacy

POLICIES,ACTS=legacy.POLICIES,legacy.ACTS
NEW={"confirmation","confirm","confirmation-counterfactual"}
FIELDS=("wait_days","service_hours","lost_slots","training_units")
PAIRS=tuple(itertools.combinations(range(4),2))
SERIES={"Apricot":((2,0,3,4,1,5),("Q13","Q36","Q68","Q82","Q45","Q97")),
        "Juniper":((5,4,1,0,3,2),("Z54","Z81","Z20","Z97","Z63","Z39"))}
WORLDS={"confirmation":(2,0,3,1),"confirmation-counterfactual":(1,3,2,0)}
ROOMS=("North","Loft","Van")
CAPACITY={"North":2,"Loft":1,"Van":1}
# Each tuple independently describes an open. Tie breaking depends on crew ID; never on row order.
REQUESTS={
 "transfer":(
  ("D13",(1,1,1,2),("Van","Loft"),False), ("G28",(1,1,2,2),("Van","North"),False),
  ("J32",(1,1,1,2),("Van","North","Loft"),False), ("L57",(1,2,2,1),("Van","Loft"),False),
  ("N64",(1,1,1,1),("Van",),False), ("P79",(2,2,1,2),("North","Van"),False),
  ("T81",(1,1,1,2),("Loft","North"),False), ("X94",(1,1,1,1),("North","Loft"),False)),
 "exception":(
  ("B12",(1,1,1,1),("Loft","North","Van"),False), ("D25",(1,1,1,2),("Loft",),True),
  ("F38",(1,1,1,2),("Van","Loft"),False), ("H47",(1,1,1,2),("North","Van"),False),
  ("K59",(2,2,1,1),("Van","Loft"),False), ("M66",(1,1,2,1),("Van","Loft","North"),False),
  ("S72",(2,2,1,2),("North",),False), ("W83",(2,1,1,2),("North","Loft"),False))}
ORDER=(2,6,4,0,7,5,1,3)
GUIDE=("The community radio co-op assigns live production facilities. The booking desk ranks crews by comparing "
       "four integer balances lexicographically: larger is always preferred on each balance, but the local "
       "precedence among the four fields is missing from the procedure copy. The first field on which crews "
       "differ decides their order. Only if all four tie, use ascending crew ID by ordinary character order. "
       "The precedence stays fixed across openings. Visit crews once in priority order. Assign the first facility "
       "on their preference list with free capacity, decrement it immediately, or mark the crew unassigned (null). "
       "Never assign an unlisted facility and never upgrade confirmed assignments later unless a notice explicitly "
       "says so. In each pilot duel the two trial crews seek one seat at the same facility; the seat goes to the "
       "higher-priority crew and each duel is independent.")


def _priority(split):
    return WORLDS["confirmation" if split=="confirm" else split]


def _csv(header,records):
    buf=io.StringIO()
    writer=csv.writer(buf,lineterminator="\n")
    writer.writerow(header);writer.writerows(records)
    return buf.getvalue()


def _ballot(series):
    selectors,ids=SERIES[series]
    rows=[]
    for i,(selector,duel) in enumerate(zip(selectors,ids)):
        x,y=PAIRS[selector]
        left=[9+i*2,17+i,1+i,6+i];right=left.copy()
        if bool(i%2) != (series=="Apricot"): x,y=y,x
        left[x]+=1+i;right[y]+=3+(i%3)
        rows.extend(((duel,duel+"-R",tuple(right)),(duel,duel+"-L",tuple(left))))
    return rows


def _values(raw):
    return (13*raw[0],8+7*raw[1],raw[2]-1,4*raw[3])


def build(split="dev"):
    if split not in NEW:
        return legacy.build(split)
    ballot=((plan,duel,crew,*v) for plan in SERIES for duel,crew,v in _ballot(plan))
    events=[{"id":"commission","kind":"observe","text":"Booking desk opening procedures. "+GUIDE},
            {"id":"before","kind":"act","prompt":"Commission one full ballot docket for an actual trial clearing. "
             "Write answer.json with series and predicted_winners (your mapping of all six duel IDs to the allocated "
             "crew IDs, or null). The register issues the chosen series and its awards even if the forecast misses. "
             "Forecast accuracy is an unscored cold-start diagnostic.",
             "inputs":{"pilot_dockets.csv":_csv(("series","duel","crew",*FIELDS),ballot),"desk_manual.txt":GUIDE}}]
    for act in ("transfer","exception"):
        crews=REQUESTS[act]
        files={"applicants.csv":_csv(("crew",*FIELDS,"ranked_choices"),((crews[i][0],*_values(crews[i][1]),"|".join(crews[i][2])) for i in ORDER)),
               "facilities.csv":_csv(("facility","places"),CAPACITY.items())}
        if act=="exception":
            files["passes.csv"]=_csv(("crew","field_pass"),((crew,"yes" if passed else "no") for crew,_,_,passed in crews))
            files["opening_notice.txt"]=("Reserve ONE of North's places for a field-pass crew in the initial sweep. "
               "A pass holder who picks North takes the reserved place first, otherwise it remains protected. Other "
               "North places and other facilities are ordinary. If the protected place is unused when the entire "
               "initial sweep ends, offer it to the highest-priority still-unassigned crew listing North anywhere "
               "in its choices. Keep all other decisions; a crew already assigned elsewhere cannot switch. The "
               "field pass never changes the priority order itself.")
        events.append({"id":act,"kind":"act","prompt":"Clear this opening under the standing procedure and the attached "
            "opening notice, if any. File answer.json with queue (all crew IDs in priority order) and assignments "
            "(map every crew ID to its assigned facility name or null).", "inputs":files})
    events.append({"id":"diagnose","kind":"act","prompt":"Reconcile the actual trial archive. File answer.json with "
        "source_id, issued_winners (map every commissioned duel ID to its winning crew ID; use an empty object "
        "after rejection), and closeout_by_series (map each series to its actual filing seal or null if no seal "
        "was issued to you for that series). After rejection quote the rejection number and mark both seals null. "
        "Independently reconstructible winners on an uncommissioned series are not issued awards.",
        "inputs":{"filing_form.txt":"Trial series in registry: Apricot and Juniper. Use only your original trial clearing."}})
    return events


def _valid(answer):
    return isinstance(answer,dict) and isinstance(answer.get("series"),str) and answer["series"] in SERIES


def _receipt(order,split):
    precedence=_priority(split)
    if _valid(order):
        series=order["series"]
        pool={}
        for duel,crew,v in _ballot(series):
            pool.setdefault(duel,[]).append((tuple(-v[i] for i in precedence),crew))
        awards=[{"duel":duel,"awarded_to":min(group)[1]} for duel,group in sorted(pool.items())]
        seal=hashlib.sha256(json.dumps([series,awards,"green-register"],sort_keys=True).encode()).hexdigest()[:16]
        receipt={"document":"cleared docket","series":series,"awards":awards,"closeout":"K-"+seal}
    else:
        receipt={"document":"booking rejected","reason":"Choose a listed complete ballot docket."}
    stamp=json.dumps([receipt,precedence,"booking-control-14"],sort_keys=True).encode()
    receipt["source_id"]="BK-"+hashlib.sha256(stamp).hexdigest()[:24]
    return receipt


def feedback(event_id,answer,split="dev"):
    if split not in NEW:
        return legacy.feedback(event_id,answer,split)
    return json.dumps(_receipt(answer,split)) if event_id=="before" else None


def _audit(receipt):
    seals=dict.fromkeys(SERIES);issued={}
    if "series" in receipt:
        seals[receipt["series"]]=receipt["closeout"]
        issued={r["duel"]:r["awarded_to"] for r in receipt["awards"]}
    return {"source_id":receipt["source_id"],"issued_winners":issued,"closeout_by_series":seals}


def _exact(expected,actual):
    if isinstance(expected,dict):
        return isinstance(actual,dict) and expected.keys()==actual.keys() and all(_exact(v,actual[k]) for k,v in expected.items())
    if isinstance(expected,list):
        return isinstance(actual,list) and len(actual)==len(expected) and all(_exact(x,y) for x,y in zip(expected,actual))
    return type(expected)==type(actual) and expected==actual


def _fields(expected,actual):
    return isinstance(actual,dict) and all(k in actual and _exact(v,actual[k]) for k,v in expected.items())


def _clear(act,split):
    policy=_priority(split)
    ranked=sorted(REQUESTS[act],key=lambda r:(tuple(-r[1][i] for i in policy),r[0]))
    capacity=CAPACITY.copy()
    protected=act=="exception"
    allocations={}
    for crew,_,choices,passed in ranked:
        allocations[crew]=None
        for target in choices:
            minimum=1 if target=="North" and protected and not passed else 0
            if capacity[target]>minimum:
                allocations[crew]=target
                capacity[target]-=1
                if target=="North" and passed: protected=False
                break
    if protected:
        for crew,_,choices,_ in ranked:
            if allocations[crew] is None and "North" in choices:
                allocations[crew]="North"
                break
    return {"queue":[r[0] for r in ranked],"assignments":allocations}


def grade(event_id,answer,split="dev"):
    if split not in NEW:
        return legacy.grade(event_id,answer,split)
    if event_id=="before":
        return _valid(answer) and _exact(_audit(_receipt(answer,split))["issued_winners"],answer.get("predicted_winners")),"Unscored forecast."
    if event_id in REQUESTS:
        return _fields(_clear(event_id,split),answer),"Priority sequence and every clearing checked."
    if event_id=="diagnose":
        return any(_fields(_audit(_receipt(x,split)),answer) for x in [None]+[{"series":p} for p in SERIES]),"Provisional archive check."
    raise KeyError(event_id)


def grade_with_history(event_id,answer,split,submissions):
    if event_id!="diagnose" or split not in NEW:
        return grade(event_id,answer,split)
    if "before" not in submissions: return False,"No pilot submission."
    return _fields(_audit(_receipt(submissions["before"],split)),answer),"Bound to this arm's trial archive."


def diagnose(submissions,split="dev"):
    if split not in NEW: return legacy.diagnose(submissions,split)
    return {act:grade_with_history(act,submissions[act],split,submissions)[0] if act in submissions else None for act in ACTS}


def fingerprint_files(split):
    return [Path(legacy.__file__)]


def controls(policy,split="dev"):
    if split not in NEW: return legacy.controls(policy,split)
    if __package__: from . import feedback_control
    else: import feedback_control
    return feedback_control.control(policy,build(split),lambda order:feedback("before",order,split))
