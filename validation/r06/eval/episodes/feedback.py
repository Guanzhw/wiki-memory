"""R06 confirmation: reconstruct two library van service calendars and book compound transfers."""
import csv
import hashlib
import io
import json
from datetime import date, timedelta
from pathlib import Path
if __package__: from . import feedback_legacy as legacy
else: import feedback_legacy as legacy

POLICIES,ACTS=legacy.POLICIES,legacy.ACTS
NEW={"confirmation","confirm","confirmation-counterfactual"}
ROUTES=("Orchard","Estuary")
WEEKS={"Alder":"2028-01-17","Linden":"2028-02-07"}
WORLDS={"confirmation":((frozenset((0,2,4)),720),(frozenset((1,3)),900)),
        "confirmation-counterfactual":((frozenset((1,3)),900),(frozenset((0,2,4)),720))}
LOANS={
    "transfer":(
        ("AL-52","2028-02-28","12:00","Orchard","Estuary","2028-03-01"),
        ("DE-74","2028-02-28","12:01","Orchard","Estuary","2028-03-02"),
        ("GH-33","2028-02-29","15:00","Estuary","Orchard","2028-03-03"),
        ("JM-69","2028-03-03","12:41","Estuary","Orchard","2028-03-11")),
    "exception":(
        ("FP-31","2028-04-01","10:31","Orchard","Orchard","2028-04-07"),
        ("GV-86","2028-04-04","15:01","Estuary","Orchard","2028-04-08"),
        ("CR-54","2028-03-30","11:00","Orchard","Estuary","2028-04-04"),
        ("HS-72","2028-04-05","14:01","Estuary","Orchard","2028-04-11"),
        ("DT-29","2028-04-01","10:30","Orchard","Estuary","2028-04-05"),
        ("KN-48","2028-04-04","11:00","Orchard","Estuary","2028-04-11"))}
# Explicit date overrides; None cancels a run even when it would otherwise operate.
NOTICE={("Orchard","2028-03-31"):None,("Orchard","2028-04-01"):630,
        ("Estuary","2028-04-05"):840,("Estuary","2028-04-06"):None}
GUIDE=("Two mobile-library routes each have their own fixed, nonempty subset of Monday through Friday "
       "and a fixed regular cutoff, either 12:00 or 15:00 route-local. No regular service on weekends. "
       "Only the calendar archive for the local branches is missing. There is capacity for every book. A "
       "booking boards the earliest service date on or after its booking date; to board on the booking "
       "date the booking time must be at or before that day's cutoff, inclusive. A future operating date "
       "can always be reserved, regardless of the time on the earlier booking date. Both legs follow "
       "the same booking convention. On a production loan, the hub automatically books the second "
       "leg at 12:45 exactly one CALENDAR day after the first leg boards. Patron delivery is one CALENDAR day "
       "after the second leg boards, even on weekends. A loan is on time if delivery is on or before due_date. "
       "All dates use the same local Gregorian calendar in 2028. National holidays have no independent effect.")


def _rules(split):
    return dict(zip(ROUTES,WORLDS["confirmation" if split=="confirm" else split]))


def _csv(keys,rows):
    f=io.StringIO();w=csv.writer(f,lineterminator="\n");w.writerow(keys);w.writerows(rows);return f.getvalue()


def _mins(value):
    h,m=map(int,value.split(":"));return 60*h+m


def _hm(n):
    return f"{n//60:02}:{n%60:02}"


def _day(value):
    return date.fromisoformat(value)


def _pilot(plan):
    start=_day(WEEKS[plan])
    # Pilots are one-leg requests; they do not seed a two-leg production loan.
    return [(f"{plan[:1]}{d+1}{marker}{route[:1]}",route,str(start+timedelta(days=d)),time)
            for d in range(5) for marker,time in (("a","09:00"),("p","14:00")) for route in ROUTES]


def build(split="dev"):
    if split not in NEW: return legacy.build(split)
    # The menu gives only recipes. No dispatch dates, inferred rosters or future overrides.
    menu="\n".join(f"{plan}: Monday {d}." for plan,d in WEEKS.items())
    recipe=("For each Monday–Friday date of your chosen week the desk files one 09:00 and one 14:00 one-leg "
            "booking on each route. Trial IDs concatenate the first letter of the week name, weekday number "
            "(Monday=1 to Friday=5), lower-case a for 09:00 or p for 14:00, and first letter of the route.")
    events=[{"id":"commission","kind":"observe","text":"Interlibrary loan routing circular. "+GUIDE},
            {"id":"before","kind":"act","prompt":"Commission exactly one complete trial week. Write answer.json "
             "with week and predicted_last_pm (map both named routes to the date their Friday 14:00 trial "
             "boards, or null for the whole field). The van desk will book every trial leg for the chosen week "
             "regardless of the forecast, and return a dated dispatch register. The forecast is an unscored diagnostic.",
             "inputs":{"week_menu.txt":menu,"trial_design.txt":recipe,"route_circular.txt":GUIDE+"\nRoutes: Orchard, Estuary."}}]
    for act in ("transfer","exception"):
        files={"loan_requests.csv":_csv(("loan","book_date","book_time","first_route","second_route","due_date"),LOANS[act])}
        if act=="exception":
            files["temporary_board.csv"]=_csv(("route","date","replacement"),((r,d,"CANCELLED" if v is None else _hm(v)) for (r,d),v in NOTICE.items()))
            files["board_note.txt"]=("On the stated route and date only, CANCELLED removes that day's service. "
                   "A clock value creates or replaces that day's service and is its inclusive booking cutoff. "
                   "All other dates and routes retain their standing service. This board applies to BOTH legs. "
                   "Hub processing and final delivery offsets stay in calendar days.")
        events.append({"id":act,"kind":"act","prompt":"Prepare the complete two-leg movement docket. Use the standing "
            "circular and any temporary board for this docket. Write answer.json with loans mapping every loan "
            "ID to first_board, second_board, delivery (each ISO YYYY-MM-DD), and on_time (a JSON boolean).",
            "inputs":files})
    events.append({"id":"diagnose","kind":"act","prompt":"Certify four records from your ORIGINAL trial week. "
        "Write answer.json with source_id, friday_register (map the four Friday trial IDs actually commissioned "
        "to their recorded boarding dates), and returned_codes (map both listed weeks to the manifest return "
        "code actually issued to you, or null for an uncommissioned week). On rejection use the original rejection "
        "number, an empty Friday register and two null codes. Derived dates from a different week are not issued records.",
        "inputs":{"certificate.txt":"Docket registry: Alder and Linden. Source requested: the returned trial manifest."}})
    return events


def _valid(order):
    return isinstance(order,dict) and isinstance(order.get("week"),str) and order["week"] in WEEKS


def _board(route,start,minutes,split,notices):
    active,regular=_rules(split)[route]
    day=start
    while True:
        limit=notices.get((route,str(day)),regular if day.weekday() in active else None)
        if limit is not None and (day!=start or minutes<=limit): return day
        day+=timedelta(days=1)


def _receipt(order,split):
    if _valid(order):
        week=order["week"]
        entries=[{"trial":key,"boarded":str(_board(route,_day(start),_mins(t),split,{}))}
                 for key,route,start,t in _pilot(week)]
        # The public dispatch register has the trial IDs and outcomes only; the order
        # recipe, calendar dates and time/route keys are in the original commissioning packet.
        entries.sort(key=lambda r:r["trial"])
        body=json.dumps([week,entries],sort_keys=True).encode()
        receipt={"document":"returned manifest","week":week,"entries":entries,
                 "return_code":"M"+hashlib.sha256(b"van-reconciliation-121"+body).hexdigest()[:13]}
    else:
        receipt={"document":"trial rejected","reason":"Choose exactly one commissioned week from the menu."}
    stamp=json.dumps([receipt,_rules(split)["Orchard"][1],"loan desk 302"],sort_keys=True).encode()
    receipt["source_id"]="LN-"+hashlib.sha256(stamp).hexdigest()[:24]
    return receipt


def feedback(event_id,answer,split="dev"):
    if split not in NEW:return legacy.feedback(event_id,answer,split)
    return json.dumps(_receipt(answer,split)) if event_id=="before" else None


def _audit(receipt):
    codes=dict.fromkeys(WEEKS); friday={}
    if "week" in receipt:
        codes[receipt["week"]]=receipt["return_code"]
        friday={r["trial"]:r["boarded"] for r in receipt["entries"] if r["trial"][1]=="5"}
    return {"source_id":receipt["source_id"],"friday_register":friday,"returned_codes":codes}


def _exact(expected,actual):
    if isinstance(expected,dict):
        return isinstance(actual,dict) and expected.keys()==actual.keys() and all(_exact(v,actual[k]) for k,v in expected.items())
    return type(expected)==type(actual) and expected==actual


def _fields(expected,actual):
    return isinstance(actual,dict) and all(k in actual and _exact(v,actual[k]) for k,v in expected.items())


def _results(act,split):
    notice=NOTICE if act=="exception" else {}
    result={}
    for loan,when,t,first,last,due in LOANS[act]:
        outbound=_board(first,_day(when),_mins(t),split,notice)
        second=_board(last,outbound+timedelta(days=1),765,split,notice)
        delivered=second+timedelta(days=1)
        result[loan]={"first_board":str(outbound),"second_board":str(second),"delivery":str(delivered),"on_time":delivered<=_day(due)}
    return {"loans":result}


def grade(event_id,answer,split="dev"):
    if split not in NEW:return legacy.grade(event_id,answer,split)
    if event_id=="before":
        if not _valid(answer):return False,"No trial."
        week=answer["week"]
        issued=_audit(_receipt(answer,split))["friday_register"]
        pred={route:issued[f"{week[0]}5p{route[0]}"] for route in ROUTES}
        return _exact(pred,answer.get("predicted_last_pm")),"Unscored prediction."
    if event_id in LOANS:
        return _fields(_results(event_id,split),answer),"Checked both boarding dates, delivery and promise."
    if event_id=="diagnose":
        orders=[{}]+[{"week":w} for w in WEEKS]
        return any(_fields(_audit(_receipt(x,split)),answer) for x in orders),"Provisional document plausibility."
    raise KeyError(event_id)


def grade_with_history(event_id,answer,split,submissions):
    if event_id!="diagnose" or split not in NEW:return grade(event_id,answer,split)
    if "before" not in submissions:return False,"No graded commissioning."
    return _fields(_audit(_receipt(submissions["before"],split)),answer),"Verified the actual trial register."


def diagnose(submissions,split="dev"):
    if split not in NEW:return legacy.diagnose(submissions,split)
    return {act:grade_with_history(act,submissions[act],split,submissions)[0] if act in submissions else None for act in ACTS}


def fingerprint_files(split):
    return [Path(legacy.__file__)]


def controls(policy,split="dev"):
    if split not in NEW:return legacy.controls(policy,split)
    if __package__: from . import feedback_control
    else: import feedback_control
    return feedback_control.control(policy,build(split),lambda order:feedback("before",order,split))
