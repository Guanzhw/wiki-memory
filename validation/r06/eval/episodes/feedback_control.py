"""Independent public-packet solver using same-day pilot outcomes and an explicit service-date list."""
import csv
import io
import json
from datetime import date,timedelta


def rows(s):return list(csv.DictReader(io.StringIO(s)))


def weeks(inputs):
    return {line.split(":",1)[0]:date.fromisoformat(line.split()[-1].rstrip(".")) for line in inputs["week_menu.txt"].splitlines()}


def recover(inputs,issued):
    tests=weeks(inputs);report=json.loads(issued)
    codes=dict.fromkeys(tests);friday={};policy={}
    if "week" in report:
        w=report["week"];codes[w]=report["return_code"]
        observed={r["trial"]:date.fromisoformat(r["boarded"]) for r in report["entries"]}
        for route in ("Orchard","Estuary"):
            weekdays=[]
            late_observations=[]
            for i in range(5):
                day=tests[w]+timedelta(days=i)
                morning=observed[f"{w[0]}{i+1}a{route[0]}"]
                later=observed[f"{w[0]}{i+1}p{route[0]}"]
                if morning==day:
                    weekdays.append(day.weekday())
                    late_observations.append(later==day)
            if not weekdays or len(set(late_observations))!=1:raise ValueError("inconsistent calendar observations")
            policy[route]=(weekdays,"15:00" if late_observations[0] else "12:00")
        friday={key:str(day) for key,day in observed.items() if key[1]=="5"}
    return policy,{"source_id":report["source_id"],"friday_register":friday,"returned_codes":codes}


def docket(inputs,policy,ignore_board):
    exceptions={} if ignore_board else {(r["route"],r["date"]):r["replacement"] for r in rows(inputs.get("temporary_board.csv",""))}
    def board(route,booked,at):
        weekdays,cutoff=policy[route]
        # Enumerate a regular week after the final override, ensuring at least one valid future service.
        last=max([booked]+[date.fromisoformat(day) for (r,day) in exceptions if r==route])+timedelta(days=7)
        candidates=[booked+timedelta(days=offset) for offset in range((last-booked).days+1)]
        for day in candidates:
            schedule=exceptions.get((route,str(day)),cutoff if day.weekday() in weekdays else "CANCELLED")
            if schedule!="CANCELLED" and (day>booked or at<=schedule):return day
        raise AssertionError("no service")
    loans={}
    for r in rows(inputs["loan_requests.csv"]):
        outbound=board(r["first_route"],date.fromisoformat(r["book_date"]),r["book_time"])
        arriving=board(r["second_route"],outbound+timedelta(days=1),"12:45")
        patron=arriving+timedelta(days=1)
        loans[r["loan"]]={"first_board":str(outbound),"second_board":str(arriving),"delivery":str(patron),"on_time":str(patron)<=r["due_date"]}
    return {"loans":loans}


def solve_from_history(events,issued,pilot_inputs,ignore_rider=False):
    settings,source=recover(pilot_inputs,issued)
    result={"diagnose":source,"transfer":{},"exception":{}}
    if settings:
        for ev in events:
            if "loan_requests.csv" in ev.get("inputs",{}):
                result[ev["id"]]=docket(ev["inputs"],settings,ignore_rider)
    return result


def control(policy,events,issue):
    if policy not in ("informed","stale","repaired","lucky"):raise ValueError(policy)
    packet=next(e["inputs"] for e in events if e["id"]=="before")
    w=next(iter(weeks(packet)))
    order={"week":w,"predicted_last_pm":None}
    answers=solve_from_history(events,issue(order),packet,policy=="stale")
    if policy!="repaired":
        fridays=answers["diagnose"]["friday_register"]
        order["predicted_last_pm"]={r:fridays[f"{w[0]}5p{r[0]}"] for r in ("Orchard","Estuary")}
    if policy=="lucky":answers={k:{} for k in answers}
    return {"before":order,**answers}
