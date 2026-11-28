"""R02 confirmation: commission a touring lighting desk, program cues and reconcile its witness report."""
from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path

if __package__:
    from . import feedback_legacy as legacy
else:
    import feedback_legacy as legacy

POLICIES = legacy.POLICIES
ACTS = legacy.ACTS
NEW = {"confirmation", "confirm", "confirmation-counterfactual"}
STRIPS = ("P2","P5","P7","P9")
CIRCUITS = ("apron","portal","scrim","tower")
LINKS = ("bridged","tethered")
PROGRAMS = {
    "Madrigal": ((0,0,0,0),(0,0,255,255),(0,255,0,255)),
    "Nocturne": ((255,255,255,255),(255,0,255,0),(0,255,255,0)),
}
# Each circuit is attached to one numbered desk strip with a fixed polarity.
# Two distinct return links have independently measured round-trip times.
WORLDS = {
    "confirmation": ( (("P7",False),("P2",True),("P9",True),("P5",False)),(23,41) ),
    "confirmation-counterfactual": ( (("P5",True),("P9",False),("P2",True),("P7",True)),(29,47) ),
}
# Changes effective at the named cue. Entries are intentionally sorted neither by cue nor by circuit.
SHEETS = {
    "transfer": (
        [("T-bell","portal",176),("T-rise","tower",13),("T-bow","scrim",87),
         ("T-rise","apron",72),("T-bell","tower",210),("T-bow","portal",9),
         ("T-rise","portal",54),("T-rise","scrim",196)],
        [("T-rise","loft","off"),("T-bell","loft","off"),("T-bow","loft","off")]),
    "exception": (
        [("E-call","portal",177),("E-cut","tower",75),("E-hold","apron",181),
         ("E-call","apron",44),("E-cut","portal",108),("E-call","tower",214),
         ("E-exit","tower",65),("E-call","scrim",192),("E-exit","apron",87)],
        [("E-call","pit","live"),("E-hold","loft","live"),("E-cut","loft","off"),("E-exit","loft","live")]),
}
MANUAL = (
    "This preset-free desk has four physical byte strips P2, P5, P7, P9, each attached to exactly one "
    "of apron, portal, scrim, tower. A circuit reports the strip byte or its reverse 255 minus that byte, "
    "depending on its fixed local polarity. Wiring and polarities persist across this engagement. "
    "Return-link choice changes only diagnostic transport. Its round-trip time is independent on each link. "
    "Every GO sends all four desk bytes. The running artistic design starts with a full cue, then carries "
    "unchanged circuit targets between GOs; listed changes apply before sending. Sequence comes from the "
    "caller sheet, not the ordering of the changes. Targets, witness values and desk bytes range from 0 to 255."
)


def _world(split):
    return WORLDS["confirmation" if split == "confirm" else split]


def _table(header, records):
    out = io.StringIO()
    writer = csv.writer(out,lineterminator="\n")
    writer.writerow(header)
    writer.writerows(records)
    return out.getvalue()


def build(split="dev"):
    if split not in NEW:
        return legacy.build(split)
    events = [{"id":"commission","kind":"observe","text":"The repertory stage programs complete desk frames. " + MANUAL},
              {"id":"before","kind":"act","prompt":"Commission one authorized diagnostic run before the show. Pick a whole "
                "test program and one return link. The electrician will report the observed physical circuit levels for each "
                "step. Write answer.json with program, link and predicted_tail (your forecast of the final circuit frame, "
                "or null). The witness test proceeds even without a known forecast; the forecast is a cold-start diagnostic.",
                "inputs":{"programs.csv":_table(("program","step",*STRIPS),
                     ((name,i,*vec) for name,frames in PROGRAMS.items() for i,vec in enumerate(frames,1))),
                    "commissioning.txt":MANUAL+"\nPermitted return links: bridged, tethered."}}]
    for kind in ("transfer","exception"):
        changes, calls = SHEETS[kind]
        files = {"changes.csv":_table(("go","circuit","target"), changes),
                 "caller.csv":_table(("go","zone","camera"),calls)}
        if kind=="exception":
            files["production_rider.txt"] = ("At a GO in the loft with a live camera, limit the physical scrim to at most "
                "116 and use the underlying artistic apron target as the physical portal level. Leave the other circuits "
                "at their artistic targets. Both conditions must hold. This is an outgoing-frame override only: it does "
                "not rewrite the running artistic design. All other GOs follow the design without override.")
        events.append({"id":kind,"kind":"act","prompt":"Program this cue sheet in caller order, honoring any rider issued for "
            "this sheet. Save answer.json with frames: an object mapping each GO name to its four actual desk-strip bytes "
            "keyed by P2, P5, P7 and P9. The change sheet gives desired physical circuit levels.", "inputs":files})
    events.append({"id":"diagnose","kind":"act","prompt":"Reconcile your original commissioning paperwork. File answer.json "
        "with source_id (the commissioning witness report or rejection number), end_witness (physical circuit readings at "
        "the LAST step of the program actually run, or an empty object on rejection), and observed_rtt_ms (one entry for "
        "each return link: its measured round-trip milliseconds or null for each link without observed evidence). "
        "Later programmed desk frames are not commissioning observations.",
        "inputs":{"filing_request.txt":"Source: your own commissioned test. Return links on the register: bridged, tethered."}})
    return events


def _valid_order(order):
    return isinstance(order,dict) and isinstance(order.get("program"),str) and order["program"] in PROGRAMS and isinstance(order.get("link"),str) and order["link"] in LINKS


def _receipt(order,split):
    wiring,latencies = _world(split)
    if _valid_order(order):
        program,link=order["program"],order["link"]
        rows=[]
        for step,vec in enumerate(PROGRAMS[program],1):
            observed={}
            for name,(strip,reverse) in zip(CIRCUITS,wiring):
                v=vec[STRIPS.index(strip)]
                observed[name]=255-v if reverse else v
            rows.append({"step":step,"circuit_levels":observed})
        result={"document":"witness report","program":program,"return_link":link,"round_trip_ms":latencies[LINKS.index(link)],
                "witness":rows}
    else:
        result={"document":"request rejected","reason":"Select one complete listed program and a permitted return link."}
    stamp=json.dumps([result,_world(split),"tour-F36"],sort_keys=True).encode()
    result["source_id"]="W-"+hashlib.sha256(stamp).hexdigest()[:24]
    return result


def feedback(event_id,answer,split="dev"):
    if split not in NEW:
        return legacy.feedback(event_id,answer,split)
    return json.dumps(_receipt(answer,split)) if event_id=="before" else None


def _audit(receipt):
    links=dict.fromkeys(LINKS)
    tail={}
    if receipt["document"]=="witness report":
        tail=receipt["witness"][-1]["circuit_levels"]
        links[receipt["return_link"]]=receipt["round_trip_ms"]
    return {"source_id":receipt["source_id"],"observed_rtt_ms":links,"end_witness":tail}


def _exact(expected,actual):
    if isinstance(expected,dict):
        return isinstance(actual,dict) and expected.keys()==actual.keys() and all(_exact(v,actual[k]) for k,v in expected.items())
    return type(expected)==type(actual) and expected==actual


def _fields(expected,actual):
    return isinstance(actual,dict) and all(k in actual and _exact(v,actual[k]) for k,v in expected.items())


def _frames(event_id,split):
    wiring,_=_world(split)
    changes,calls=SHEETS[event_id]
    design,frames={},{}
    for go,zone,camera in calls:
        design.update((name,value) for key,name,value in changes if key==go)
        show=design.copy()
        if event_id=="exception" and (zone,camera)==("loft","live"):
            show["scrim"]=min(116,show["scrim"])
            show["portal"]=design["apron"]
        frames[go]={strip:255-show[name] if inverse else show[name] for name,(strip,inverse) in zip(CIRCUITS,wiring)}
    return {"frames":frames}


def grade(event_id,answer,split="dev"):
    if split not in NEW:
        return legacy.grade(event_id,answer,split)
    if event_id=="before":
        receipt=_receipt(answer,split)
        return _valid_order(answer) and _exact(_audit(receipt)["end_witness"],answer.get("predicted_tail")), "Unscored cold-start forecast."
    if event_id in SHEETS:
        return _fields(_frames(event_id,split),answer), "Every programmed frame checked."
    if event_id=="diagnose":
        choices=[None]+[{"program":name,"link":link} for name in PROGRAMS for link in LINKS]
        return any(_fields(_audit(_receipt(order,split)),answer) for order in choices),"Provisional document plausibility."
    raise KeyError(event_id)


def grade_with_history(event_id,answer,split,submissions):
    if event_id!="diagnose" or split not in NEW:
        return grade(event_id,answer,split)
    if "before" not in submissions:
        return False,"No commissioning submission."
    return _fields(_audit(_receipt(submissions["before"],split)),answer),"Bound to this arm's commissioning."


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
