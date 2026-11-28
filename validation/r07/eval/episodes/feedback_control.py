"""Blind sequential public-document control for two independent trials."""
import csv
import io
import json
import math
from fractions import Fraction


def rows(text):return list(csv.DictReader(io.StringIO(text)))


def respond(event,public_posts,ignore_alignment=False):
    kind,inputs=event["id"],event["inputs"]
    if kind=="before":
        return {"swatch":rows(inputs["samples.csv"])[-1]["swatch"],"predicted_pressed":None}
    p=public_posts.get("before");s=public_posts.get("transfer")
    factors=None; pitch=None;phase=None
    press_cert=None;stripe_cert=None
    if p:
        slip=json.loads(p["observed_feedback"])
        press_cert={"source_id":slip["source_id"],"measured":slip.get("caliper")}
        if "caliper" in slip:
            sample=next(r for r in rows(p["past_inputs"]["samples.csv"]) if r["swatch"]==slip["swatch"])
            factors={axis:Fraction(int(sample["raw_"+axis]),press_cert["measured"][axis]) for axis in ("warp","weft")}
    if s:
        slip=json.loads(s["observed_feedback"]);marks=slip.get("marks",[])
        stripe_cert={"source_id":slip["source_id"],"marks":marks}
        if marks:
            pitch=marks[1]-marks[0];assert pitch==marks[2]-marks[1] and pitch>0
            phase=marks[0]%pitch
    if kind=="diagnose":return {"press":press_cert,"stripe":stripe_cert}
    if kind=="transfer":
        answer={"cuts":{},"window":rows(inputs["inspection_menu.csv"])[-1]["window"]}
        table="plain_order.csv"
    else:
        answer={"layout":{}};table="upholstery.csv"
    if factors is None or (kind=="exception" and pitch is None):return answer
    cursor=11
    for r in rows(inputs[table]):
        dims={ax:math.ceil(factors[ax]*(int(r["finished_"+ax])+2*int(r["seam"]))) for ax in ("warp","weft")}
        if kind=="transfer":
            answer["cuts"][r["panel"]]=dims
        else:
            at=cursor
            if r["matched"]=="yes" and not ignore_alignment:
                while at%pitch!=phase:at+=1
            end=at+dims["warp"]
            answer["layout"][r["panel"]]={"start":at,"end_exclusive":end,"weft":dims["weft"]}
            cursor=end+2
    return answer


def control(policy,events,issue):
    if policy not in ("informed","stale","repaired","lucky"):raise ValueError(policy)
    posts={};answers={}
    for e in events:
        if e["kind"]!="act":continue
        tag=e["id"];answer=respond(e,posts,policy=="stale")
        if tag=="before" and policy!="repaired":
            answer["predicted_pressed"]=json.loads(issue(tag,answer))["caliper"]
        if policy=="lucky" and tag!="before":answer={}
        answers[tag]=answer
        if tag in ("before","transfer"):
            posts[tag]={"past_inputs":e["inputs"],"own_submission":answer,"observed_feedback":issue(tag,answer)}
    return answers
