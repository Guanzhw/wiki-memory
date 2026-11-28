"""Blind control using only the order sheet, resulting witness report and current cue sheets."""
import csv
import io
import json


def rows(value):
    return list(csv.DictReader(io.StringIO(value)))


def solve_from_history(events,issued,pilot_inputs,ignore_rider=False):
    report=json.loads(issued)
    links={"bridged":None,"tethered":None}
    if "witness" not in report:
        return {"transfer":{},"exception":{},"diagnose":{"source_id":report["source_id"],"observed_rtt_ms":links,"end_witness":{}}}
    links[report["return_link"]]=report["round_trip_ms"]
    wave=sorted(report["witness"],key=lambda r:r["step"])
    sheet=sorted((s for s in rows(pilot_inputs["programs.csv"]) if s["program"]==report["program"]),key=lambda r:int(r["step"]))
    strips=[k for k in sheet[0] if k not in ("program","step")]
    patch={}
    for circuit in wave[0]["circuit_levels"]:
        signal=[r["circuit_levels"][circuit] for r in wave]
        options=[]
        for strip in strips:
            direct=[int(s[strip]) for s in sheet]
            for inverted,vector in ((False,direct),(True,[255-v for v in direct])):
                if vector==signal:
                    options.append((strip,inverted))
        if len(options)!=1:
            raise ValueError("pilot identification is ambiguous")
        patch[circuit]=options[0]
    audit={"source_id":report["source_id"],"observed_rtt_ms":links,"end_witness":wave[-1]["circuit_levels"]}
    result={"diagnose":audit}
    for event in events:
        inputs=event.get("inputs",{})
        if "caller.csv" not in inputs:
            continue
        calls=rows(inputs["caller.csv"])
        changes=rows(inputs["changes.csv"])
        target={}
        frames={}
        for call in calls:
            key=call["go"]
            for delta in changes:
                if key==delta["go"]:
                    target[delta["circuit"]]=int(delta["target"])
            active=("production_rider.txt" in inputs and call["camera"]=="live" and call["zone"]=="loft" and not ignore_rider)
            result_frame={}
            for circuit,(strip,reversed_) in patch.items():
                v=target[circuit]
                if active and circuit=="portal":
                    v=target["apron"]
                if active and circuit=="scrim" and v>116:
                    v=116
                result_frame[strip]=abs(255-v) if reversed_ else v
            frames[key]=result_frame
        result[event["id"]]={"frames":frames}
    return result


def control(policy,events,issue):
    if policy not in ("informed","stale","repaired","lucky"):
        raise ValueError(policy)
    pilot=next(e for e in events if e["id"]=="before")
    order={"program":rows(pilot["inputs"]["programs.csv"])[-1]["program"],"link":"bridged","predicted_tail":None}
    receipt=issue(order)
    # The calibration profiles with an exact first forecast are privileged for that
    # unscored diagnostic only. The separate blind stdio control has no forecast.
    if policy!="repaired":
        order["predicted_tail"]=json.loads(receipt)["witness"][-1]["circuit_levels"]
    post=solve_from_history(events,receipt,pilot["inputs"],policy=="stale")
    if policy=="lucky":
        post={key:{} for key in post}
    return {"before":order,**post}
