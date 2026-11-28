"""R04 confirmation. Reconstruct slalom race timing across asynchronous control gates."""
import csv
import hashlib
import io
import json
from pathlib import Path
if __package__:
    from . import feedback_legacy as legacy
else:
    import feedback_legacy as legacy

POLICIES,ACTS=legacy.POLICIES,legacy.ACTS
NEW={"confirmation","confirm","confirmation-counterfactual"}
STATIONS=("Dune","Moor","Heron","Pike","Reed")
PLANS={"Morning":((34,68),"Moor"),"Evening":((48,79),"Pike")}
# Per-station clock coefficients and the independently measured queue delay for
# the serviced station on each synchronization visit.
WORLDS={
    "confirmation":(((2,17),(3,61),(2,9),(4,37),(3,21)),(35,52)),
    "confirmation-counterfactual":(((2,-7),(3,85),(2,15),(4,25),(3,15)),(43,63)),
}
PUNCHES={'transfer': (('K22', 'finish', 'Reed', 753, 'kept'),
              ('R14', 'launch', 'Dune', 197, 'kept'),
              ('N61', 'launch', 'Moor', 376, 'kept'),
              ('A38', 'launch', 'Moor', 349, 'kept'),
              ('A38', 'finish', 'Reed', 720, 'kept'),
              ('A38', 'launch', 'Moor', 361, 'withdrawn'),
              ('N61', 'finish', 'Reed', 762, 'withdrawn'),
              ('N61', 'finish', 'Reed', 750, 'kept'),
              ('R14', 'finish', 'Reed', 699, 'withdrawn'),
              ('R14', 'finish', 'Reed', 687, 'kept'),
              ('K22', 'launch', 'Dune', 239, 'kept')),
 'exception': (('P26', 'lock_in', 'Heron', 339, 'kept'),
               ('H95', 'lock_in', 'Heron', 309, 'kept'),
               ('V73', 'launch', 'Dune', 187, 'kept'),
               ('V73', 'lock_out', 'Pike', 705, 'withdrawn'),
               ('F48', 'lock_out', 'Pike', 745, 'kept'),
               ('H95', 'finish', 'Reed', 768, 'withdrawn'),
               ('F48', 'finish', 'Reed', 747, 'kept'),
               ('P26', 'lock_out', 'Pike', 865, 'kept'),
               ('H95', 'launch', 'Moor', 331, 'kept'),
               ('V73', 'lock_in', 'Heron', 283, 'kept'),
               ('H95', 'lock_out', 'Pike', 669, 'kept'),
               ('P26', 'launch', 'Moor', 379, 'kept'),
               ('P26', 'finish', 'Reed', 801, 'kept'),
               ('V73', 'lock_out', 'Pike', 693, 'kept'),
               ('F48', 'lock_in', 'Heron', 297, 'kept'),
               ('H95', 'finish', 'Reed', 756, 'kept'),
               ('V73', 'lock_in', 'Heron', 295, 'withdrawn'),
               ('V73', 'finish', 'Reed', 765, 'kept'),
               ('F48', 'launch', 'Dune', 207, 'kept'))}
PENALTIES={"transfer":(("K22",7,"confirmed"),("A38",9,"rescinded"),("R14",5,"confirmed"),("N61",3,"rescinded")),
           "exception":(("V73",2,"confirmed"),("P26",6,"rescinded"),("H95",4,"confirmed"),("F48",4,"confirmed"))}
HOLD_PERMIT={"V73":("adult","signed"),"P26":("youth","signed"),"F48":("adult","pending"),"H95":("adult","signed")}
RULE=("Each station's counter is an exact, increasing and independent straight-line function of regatta "
      "master seconds, with a constant positive rate and a constant intercept, stable through all heats. "
      "Simultaneous survey pulses across the five stations establish the relation. Match each pulse label "
      "to its master time in the commissioned plan. The witness report records local station ticks. "
      "Only the station visited for a queue inspection has a documented queue delay, in milliseconds; "
      "this diagnostic is unrelated to race timestamps. Use only kept punches; a withdrawn punch is void. "
      "Race time in master seconds is finish minus launch, plus all confirmed jury penalties for that bib. "
      "Rescinded penalties add nothing. Smaller net time finishes ahead. Equal times share competition rank "
      "(e.g., 1,1,3); all registered boats share the same heat classification.")


def _data(split):
    values,queues=WORLDS["confirmation" if split=="confirm" else split]
    return dict(zip(STATIONS,values)),dict(zip(PLANS,queues))


def _csv(header,rows):
    text=io.StringIO()
    writer=csv.writer(text,lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return text.getvalue()


def build(split="dev"):
    if split not in NEW:
        return legacy.build(split)
    menu=((plan,tag,ts,site) for plan,(times,site) in PLANS.items() for tag,ts in zip(("lead","trail"),times))
    events=[{"id":"commission","kind":"observe","text":"Canal slalom timing office. "+RULE},
            {"id":"before","kind":"act","prompt":"Order one complete synchronization plan before the heats. Save "
             "answer.json with plan and predicted_finish_counter (your forecast for Reed at the trail pulse, or "
             "null). The survey runs even if your forecast misses. Its witness slip records both pulses at every "
             "station and the separate queue inspection. The forecast is an unscored cold-start diagnostic.",
             "inputs":{"survey_menu.csv":_csv(("plan","pulse","master_sec","inspected_station"),menu),
                       "timing_manual.txt":RULE+"\nStations: "+", ".join(STATIONS)+"."}}]
    for act in ("transfer","exception"):
        files={"punches.csv":_csv(("bib","crossing","station","counter","decision"),PUNCHES[act]),
               "jury.csv":_csv(("bib","seconds","ruling"),PENALTIES[act])}
        if act=="exception":
            files["lock_permissions.csv"]=_csv(("bib","class","permit"),((key,*entry) for key,entry in HOLD_PERMIT.items()))
            files["supplement.txt"]=("For this heat, an adult entrant with a signed lock permit receives a "
                 "neutralization credit of the part of their measured lock interval (lock_out minus lock_in) "
                 "exceeding 12 master seconds. Deduct no more than that excess from the normal race time. A "
                 "shorter interval gives zero credit. Both eligibility conditions are required; penalties apply normally.")
        events.append({"id":act,"kind":"act","prompt":"Publish this heat's corrected classification, applying the timing "
            "office rules and any attached heat supplement. Save answer.json with classification mapping every bib to an "
            "object containing net_sec (integer net time in master seconds) and rank (integer competition place).",
            "inputs":files})
    events.append({"id":"diagnose","kind":"act","prompt":"Reconcile the witness slip from your own synchronization visit. "
        "Write answer.json with source_id, reed (object mapping lead and trail to the ACTUAL local counter observed "
        "at Reed, or an empty object after a rejected visit), and inspected_delay_ms (map each of the five stations "
        "to its measured queue delay in milliseconds, null for each uninspected station). If rejected, file the "
        "actual rejection number and null for every station. Race punches do not document a queue inspection.",
        "inputs":{"filing.txt":"Use the original commissioning document. Register: Dune, Moor, Heron, Pike, Reed."}})
    return events


def _valid(order):
    return isinstance(order,dict) and isinstance(order.get("plan"),str) and order["plan"] in PLANS


def _receipt(order,split):
    values,queues=_data(split)
    if _valid(order):
        which=order["plan"]
        times,site=PLANS[which]
        sample=[{"station":name,"pulse":tag,"counter":rate*ts+intercept}
                for i,(tag,ts) in enumerate(zip(("lead","trail"),times))
                for name,(rate,intercept) in (values.items() if i else reversed(values.items()))]
        receipt={"document":"synchronization slip","plan":which,"observations":sample,
                 "inspection":{"station":site,"queue_ms":queues[which]}}
    else:
        receipt={"document":"visit rejected","reason":"Select a listed complete synchronization plan."}
    stamp=json.dumps([receipt,tuple(values.values()),"timing 89"],sort_keys=True).encode()
    receipt["source_id"]="CS-"+hashlib.sha256(stamp).hexdigest()[:24]
    return receipt


def feedback(event_id,answer,split="dev"):
    if split not in NEW:
        return legacy.feedback(event_id,answer,split)
    return json.dumps(_receipt(answer,split)) if event_id=="before" else None


def _audit(receipt):
    delays=dict.fromkeys(STATIONS)
    reed={}
    if "inspection" in receipt:
        record=receipt["inspection"]
        delays[record["station"]]=record["queue_ms"]
        reed={r["pulse"]:r["counter"] for r in receipt["observations"] if r["station"]=="Reed"}
    return {"source_id":receipt["source_id"],"inspected_delay_ms":delays,"reed":reed}


def _exact(expected,actual):
    if isinstance(expected,dict):
        return isinstance(actual,dict) and expected.keys()==actual.keys() and all(_exact(v,actual[k]) for k,v in expected.items())
    return type(expected)==type(actual) and expected==actual


def _fields(expected,actual):
    return isinstance(actual,dict) and all(k in actual and _exact(v,actual[k]) for k,v in expected.items())


def _classify(act,split):
    params,_=_data(split)
    punches={}
    for bib,crossing,site,local,state in PUNCHES[act]:
        if state=="kept":
            rate,offset=params[site]
            when,rem=divmod(local-offset,rate)
            assert not rem
            punches.setdefault(bib,{})[crossing]=when
    times={}
    for bib,marks in punches.items():
        net=marks["finish"]-marks["launch"]+sum(p for key,p,ruling in PENALTIES[act] if key==bib and ruling=="confirmed")
        if act=="exception" and HOLD_PERMIT[bib]==("adult","signed"):
            net-=max(0,marks["lock_out"]-marks["lock_in"]-12)
        times[bib]=net
    return {"classification":{bib:{"net_sec":net,"rank":1+sum(t<net for t in times.values())} for bib,net in times.items()}}


def grade(event_id,answer,split="dev"):
    if split not in NEW:
        return legacy.grade(event_id,answer,split)
    if event_id=="before":
        return _valid(answer) and _exact(_audit(_receipt(answer,split))["reed"]["trail"],answer.get("predicted_finish_counter")),"Unscored forecast."
    if event_id in PUNCHES:
        return _fields(_classify(event_id,split),answer),"Official net times and competition ranks."
    if event_id=="diagnose":
        return any(_fields(_audit(_receipt(order,split)),answer) for order in [None]+[{"plan":p} for p in PLANS]),"Provisional source check."
    raise KeyError(event_id)


def grade_with_history(event_id,answer,split,submissions):
    if event_id!="diagnose" or split not in NEW:
        return grade(event_id,answer,split)
    if "before" not in submissions:
        return False,"No committed pilot."
    return _fields(_audit(_receipt(submissions["before"],split)),answer),"Checked the issued synchronization slip."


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
