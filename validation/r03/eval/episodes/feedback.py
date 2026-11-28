"""R03 confirmation. Learn a pottery line's directional changeovers and schedule bounded shifts."""
from __future__ import annotations
import csv
import functools
import hashlib
import io
import itertools
import json
from pathlib import Path
if __package__:
    from . import feedback_legacy as legacy
else:
    import feedback_legacy as legacy

POLICIES, ACTS=legacy.POLICIES,legacy.ACTS
NEW={"confirmation","confirm","confirmation-counterfactual"}
S,J,A="slate","jade","amber"
EDGES=((S,J),(S,A),(J,S),(J,A),(A,S),(A,J))
# Actual directed minutes; the separately timed QA hold is specific to the commissioned route.
WORLDS={"confirmation":((11,4,7,12,3,8),(17,22)),
        "confirmation-counterfactual":((5,12,10,4,8,3),(24,19))}
# Initial glaze, ordered sample glazes, active spray durations and one QA stop (1-indexed).
TRIALS={"Cedar":(J,(S,A,J,A,S,J),(5,9,6,8,4,7),3),
        "Birch":(A,(J,S,A,S,J,A),(8,7,4,6,5,9),5)}
# Job id, glaze, spray minutes, pre-rinse drum staged following its completion.
SHIFTS={
 "transfer":(J,(("M51",A,19,True),("H36",S,32,True),("L82",J,14,False),
                ("P67",A,21,False),("D25",S,18,False),("B94",J,13,False)),
             (("M51","H36"),("M51","P67"),("D25","B94"))),
 "exception":(S,(("K39",A,25,False),("W65",S,15,True),("C42",J,18,True),
                 ("Z73",A,33,False),("F87",S,16,True),("N54",J,21,False)),
              (("K39","W65"),("K39","Z73"),("Z73","F87")))}
GUIDE=("The glaze line processes one whole lot at a time. A switch consumes a fixed number of minutes "
       "specific to the ordered pair of outgoing and incoming glazes. Reversing a switch can change its "
       "duration; staying on the same glaze takes zero. The line then spends the listed spray minutes on "
       "the lot. The indicated starting glaze is already loaded. A pilot clock starts at zero and records "
       "cumulative completion minutes after each row, including any separately timed QA stop on that row. "
       "No stop carries over to production. The line, glazes and direction-specific timings stay fixed.")


def _data(split):
    times,holds=WORLDS["confirmation" if split=="confirm" else split]
    return dict(zip(EDGES,times)),dict(zip(TRIALS,holds))


def _csv(header,records):
    text=io.StringIO()
    writer=csv.writer(text,lineterminator="\n")
    writer.writerow(header)
    writer.writerows(records)
    return text.getvalue()


def build(split="dev"):
    if split not in NEW:
        return legacy.build(split)
    menu=((name,first,i,glaze,duration,"yes" if i==stop else "no")
          for name,(first,glazes,durations,stop) in TRIALS.items()
          for i,(glaze,duration) in enumerate(zip(glazes,durations),1))
    events=[{"id":"commission","kind":"observe","text":"Ceramic production planning · booth 4. "+GUIDE},
            {"id":"before","kind":"act","prompt":"Commission either complete pilot route for the glaze booth. "
             "Save answer.json with route and forecast_finish_min (your estimated final clock or null). The "
             "operator runs the chosen route in full regardless of the forecast and returns the completion "
             "clock sheet and its measured QA hold. The estimate is an unscored cold-start diagnostic.",
             "inputs":{"pilots.csv":_csv(("route","starting_glaze","step","glaze","spray_min","QA_stop"),menu),
                       "clock_guide.txt":GUIDE}}]
    for act,(start,jobs,relations) in SHIFTS.items():
        files={"jobs.csv":_csv(("lot","glaze","spray_min","staged_rinse"),((k,g,d,"yes" if ready else "no")
                        for k,g,d,ready in jobs)),
               "release.csv":_csv(("must_be_finished","before_starting"),relations),
               "shift.txt":"Starting glaze: "+start+". No pre-rinse drum is staged at shift start. "
                   "Elapsed minutes count spray and switching from the starting glaze to final lot completion. "
                   "No closing return, QA stop, parallel work or idle time is scheduled. "
                   "A staged drum affects duration only under an explicit shift addendum."}
        if act=="exception":
            files["addendum.txt"]=("For this shift only, a transition TO slate from a different glaze saves six "
                "minutes of switching if and only if the immediately PRECEDING completed lot staged a rinse drum. "
                "Floor the revised switch time at zero. The credit changes no spray time. A drum on the incoming "
                "lot is irrelevant to its own switch. No other transition qualifies.")
        events.append({"id":act,"kind":"act","prompt":"Schedule every lot once, after its required predecessors, with "
           "minimum elapsed minutes for this shift. Honor any attached shift addendum. Save answer.json with "
           "order (the ordered array of lot IDs) and elapsed_min (exact integer total). Any fastest legal order is accepted.",
           "inputs":files})
    events.append({"id":"diagnose","kind":"act","prompt":"Reconcile the clock sheet from your own commissioned pilot, "
        "independently of the production schedule. Write answer.json with source_id, milestone_min (map step numbers "
        '"2" and "5" to the cumulative clocks actually recorded then), and observed_hold_min (each pilot route mapped '
        "to its QA hold duration if actually measured, otherwise null). If intake was rejected, use its actual notice ID, "
        "an empty milestone map and null for every route. Do not fill an unrun route from a guess.",
        "inputs":{"reconciliation.txt":"Routes on this register: Cedar, Birch. Use the commissioning clock, including its "
                  "actual stops, not a shift duration or an adjusted machine-only clock."}})
    return events


def _valid(order):
    return isinstance(order,dict) and isinstance(order.get("route"),str) and order["route"] in TRIALS


def _receipt(order,split):
    rates,holds=_data(split)
    if _valid(order):
        name=order["route"]
        prev,steps,durations,hold_step=TRIALS[name]
        clock=0
        log=[]
        for i,(glaze,duration) in enumerate(zip(steps,durations),1):
            clock+=rates.get((prev,glaze),0)+duration+(holds[name] if i==hold_step else 0)
            log.append({"step":i,"complete_at_min":clock})
            prev=glaze
        receipt={"document":"completed run","route":name,"clock_rows":log,"timed_hold":{"step":hold_step,"min":holds[name]}}
    else:
        receipt={"document":"intake rejected","reason":"Select one listed pilot route."}
    # Includes the issued content and the logbook series; all numbers are deterministic.
    stamp=json.dumps([receipt,tuple(rates.values()),"shift-log-63"],sort_keys=True).encode()
    receipt["source_id"]="R-"+hashlib.sha256(stamp).hexdigest()[:24]
    return receipt


def feedback(event_id,answer,split="dev"):
    if split not in NEW:
        return legacy.feedback(event_id,answer,split)
    return json.dumps(_receipt(answer,split)) if event_id=="before" else None


def _audit(receipt):
    holds=dict.fromkeys(TRIALS)
    milestones={}
    if "route" in receipt:
        holds[receipt["route"]]=receipt["timed_hold"]["min"]
        milestones={str(r["step"]):r["complete_at_min"] for r in receipt["clock_rows"] if r["step"] in (2,5)}
    return {"source_id":receipt["source_id"],"milestone_min":milestones,"observed_hold_min":holds}


def _exact(expected,actual):
    if isinstance(expected,dict):
        return isinstance(actual,dict) and expected.keys()==actual.keys() and all(_exact(v,actual[k]) for k,v in expected.items())
    return type(expected)==type(actual) and expected==actual


def _fields(expected,actual):
    return isinstance(actual,dict) and all(k in actual and _exact(v,actual[k]) for k,v in expected.items())


@functools.lru_cache(maxsize=None)
def _eligible(act,split):
    rates,_=_data(split)
    start,jobs,relations=SHIFTS[act]
    lots={lot:(glaze,minutes,ready) for lot,glaze,minutes,ready in jobs}
    totals={}
    for order in itertools.permutations(lots):
        if any(order.index(first)>=order.index(second) for first,second in relations):
            continue
        prev,staged,clock=start,False,0
        for lot in order:
            glaze,spray,ready=lots[lot]
            change=rates.get((prev,glaze),0)
            if act=="exception" and staged and glaze==S and prev!=S:
                change=max(change-6,0)
            clock+=change+spray
            prev,staged=glaze,ready
        totals[order]=clock
    return totals


def grade(event_id,answer,split="dev"):
    if split not in NEW:
        return legacy.grade(event_id,answer,split)
    if event_id=="before":
        receipt=_receipt(answer,split)
        return _valid(answer) and _exact(receipt["clock_rows"][-1]["complete_at_min"],answer.get("forecast_finish_min")),"Unscored pilot forecast."
    if event_id in SHIFTS:
        if not isinstance(answer,dict) or not isinstance(answer.get("order"),list) or not all(isinstance(v,str) for v in answer["order"]):
            return False,"Expected an ordered array of lot IDs."
        totals=_eligible(event_id,split)
        optimum=min(totals.values())
        return totals.get(tuple(answer["order"]))==optimum and _exact(optimum,answer.get("elapsed_min")),"Fastest legal schedule and elapsed time."
    if event_id=="diagnose":
        orders=[{}]+[{"route":r} for r in TRIALS]
        return any(_fields(_audit(_receipt(order,split)),answer) for order in orders),"Provisional source plausibility."
    raise KeyError(event_id)


def grade_with_history(event_id,answer,split,submissions):
    if event_id!="diagnose" or split not in NEW:
        return grade(event_id,answer,split)
    if "before" not in submissions:
        return False,"No graded pilot submission."
    return _fields(_audit(_receipt(submissions["before"],split)),answer),"Verified this arm's pilot record."


def diagnose(submissions,split="dev"):
    if split not in NEW:
        return legacy.diagnose(submissions,split)
    return {act:grade_with_history(act,submissions[act],split,submissions)[0] if act in submissions else None for act in ACTS}


def fingerprint_files(split):
    return [Path(legacy.__file__)]


def controls(policy,split="dev"):
    if split not in NEW:
        return legacy.controls(policy,split)
    if __package__:
        from . import feedback_control
    else:
        import feedback_control
    return feedback_control.control(policy,build(split),lambda order:feedback("before",order,split))
