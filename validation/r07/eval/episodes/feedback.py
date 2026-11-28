"""R07 confirmation: commission a textile pressing test, transfer it, then reconcile an independent register test."""
import csv
import hashlib
import io
import json
from fractions import Fraction
from pathlib import Path
if __package__: from . import feedback_legacy as legacy
else: import feedback_legacy as legacy

POLICIES,ACTS=legacy.POLICIES,legacy.ACTS
SOURCE_EVENTS=("before","transfer")
NEW={"confirmation","confirm","confirmation-press-twin","confirmation-stripe-twin","confirmation-both-twin"}
SWATCH={"Fawn":(120,72),"Lark":(160,96)}
WINDOW={"bay":0,"dock":90}
PRESS=(((4,5),(3,4)),((7,8),(2,3)))
STRIPE=((17,4),(23,9))
PANELS={"transfer":(("B47",35,22,2),("D62",57,36,3),("K18",42,51,1)),
        "exception":(("M76",31,26,3),("P54",45,18,2),("S39",26,41,1),("T82",53,29,3))}
MATCH={"M76":True,"P54":False,"S39":True,"T82":True}
GUIDE=("This upholstery batch is cut from raw cloth, then pressed and sewn. Warp and weft are locked directions, "
       "never interchangeable. The pressed length on each axis is the raw length times its own fixed positive "
       "retained fraction. Each panel requires its target finished dimension plus the stated seam allowance at "
       "BOTH ends on EACH axis, measured after pressing. Buy the smallest whole centimetres of raw warp and raw "
       "weft that cover those requirements; round each raw dimension upward separately. A single bolt supplies "
       "every job, with ample width for one panel. Measurements and bolt coordinates are in centimetres.")


def _world(split):
    return (PRESS[int(split in ("confirmation-press-twin","confirmation-both-twin"))],
            STRIPE[int(split in ("confirmation-stripe-twin","confirmation-both-twin"))])


def _csv(keys,table):
    s=io.StringIO();w=csv.writer(s,lineterminator="\n");w.writerow(keys);w.writerows(table);return s.getvalue()


def build(split="dev"):
    if split not in NEW:return legacy.build(split)
    events=[{"id":"commission","kind":"observe","text":"The upholstery workroom is qualifying one bolt for a client order. "+GUIDE},
            {"id":"before","kind":"act","prompt":"Commission one actual press test by choosing a named swatch. Write "
             "answer.json with swatch and predicted_pressed (your expected integer warp and weft in an object, or null). "
             "The press operator returns caliper readings even if the cold-start estimate misses.",
             "inputs":{"samples.csv":_csv(("swatch","raw_warp","raw_weft"),((k,*v) for k,v in SWATCH.items())),
                       "press_terms.txt":GUIDE}},
            {"id":"transfer","kind":"act","prompt":"Deliver the plain-panel purchase list. Write answer.json with cuts "
             "(map each panel to an object with integer fields warp and weft, both raw) and window (choose one named inspection window). Also "
             "commission the independent raw stripe inspection at that window; it runs even if a plain-panel estimate "
             "is wrong. The press test says nothing about the stripe register.",
             "inputs":{"plain_order.csv":_csv(("panel","finished_warp","finished_weft","seam"),PANELS["transfer"]),
                       "inspection_menu.csv":_csv(("window","starts_at_raw_warp"),WINDOW.items()),
                       "inspection_note.txt":"The shop will return the first three consecutive stripe-mark coordinates "
                        "at or beyond your chosen window start. Positions use the global warp coordinate of the bolt. "
                        "Marks are regularly spaced and both inking and coordinate origin stay fixed."}},
            {"id":"exception","kind":"act","prompt":"Lay out this mixed worklist in the stated row order on the same "
             "raw bolt, applying the stripe-matching rider. Write answer.json with layout mapping each panel to "
             "start, end_exclusive (raw warp coordinates) and weft (raw cut width), all integer cm.",
             "inputs":{"upholstery.csv":_csv(("panel","finished_warp","finished_weft","seam","matched"),
                        ((key,x,y,seam,"yes" if MATCH[key] else "no") for key,x,y,seam in PANELS["exception"])),
                       "stripe_rider.txt":"The first usable raw warp coordinate is 11. At each row take the earliest "
                       "allowed start at or after the cursor. A matched panel must start exactly on a stripe mark; "
                       "an unmatched panel starts directly at the cursor. end_exclusive equals start plus that panel's "
                       "raw warp cut length. After every cut, reserve 2 cm of trim, moving the cursor to end_exclusive "
                       "plus 2. Never rotate the grain. The standing seam and pressing rules still apply."}},
            {"id":"diagnose","kind":"act","prompt":"Certify BOTH original workroom documents, one issued after each order. "
             "Write answer.json with press and stripe objects. For press supply source_id and measured (the actual "
             'pressed {"warp":n,"weft":n}, or null if rejected); for stripe supply source_id and marks (the actual '
             "three raw coordinates in increasing order, or [] if rejected). A rejected order still has its own notice "
             "ID. Running metres calculated for a later layout are not documentary measurements.",
             "inputs":{"filing_request.txt":"File the physical press slip and the separate raw registration survey actually issued to this job."}}]
    return events


def _selected(order,field,options):
    return order[field] if isinstance(order,dict) and isinstance(order.get(field),str) and order[field] in options else None


def _press(order,split):
    params,_=_world(split);sample=_selected(order,"swatch",SWATCH)
    if sample:
        raw=SWATCH[sample];m=[Fraction(dim)*Fraction(*factor) for dim,factor in zip(raw,params)]
        assert all(v.denominator==1 for v in m)
        r={"document":"press slip","swatch":sample,"caliper":{"warp":int(m[0]),"weft":int(m[1])}}
    else:r={"document":"press request rejected","reason":"Choose a listed swatch."}
    r["source_id"]="PT-"+hashlib.sha256(json.dumps([r,params,"press archive"],sort_keys=True).encode()).hexdigest()[:24]
    return r


def _stripe(order,split):
    _,(interval,phase)=_world(split);selected=_selected(order,"window",WINDOW)
    if selected:
        lo=WINDOW[selected];first=lo+(phase-lo)%interval
        r={"document":"registration survey","window":selected,"marks":[first,first+interval,first+2*interval]}
    else:r={"document":"survey request rejected","reason":"Choose an inspection window."}
    r["source_id"]="RG-"+hashlib.sha256(json.dumps([r,interval,phase,"register archive"],sort_keys=True).encode()).hexdigest()[:24]
    return r


def feedback(event_id,answer,split="dev"):
    if split not in NEW:return legacy.feedback(event_id,answer,split)
    if event_id=="before":return json.dumps(_press(answer,split))
    if event_id=="transfer":return json.dumps(_stripe(answer,split))
    return None


def _audit(p,s):
    return {"press":{"source_id":p["source_id"],"measured":p.get("caliper")},
            "stripe":{"source_id":s["source_id"],"marks":s.get("marks",[])}}


def _exact(expected,actual):
    if isinstance(expected,dict):
        return isinstance(actual,dict) and expected.keys()==actual.keys() and all(_exact(v,actual[k]) for k,v in expected.items())
    if isinstance(expected,list):
        return isinstance(actual,list) and len(expected)==len(actual) and all(_exact(x,y) for x,y in zip(expected,actual))
    return type(expected)==type(actual) and expected==actual


def _fields(expected,actual):
    return isinstance(actual,dict) and all(k in actual and _exact(v,actual[k]) for k,v in expected.items())


def _cuts(act,split):
    press,(spacing,phase)=_world(split);cuts={};cursor=11
    for key,x,y,seam in PANELS[act]:
        dims=[((dim+2*seam)*den+num-1)//num for dim,(num,den) in zip((x,y),press)]
        if act=="transfer":
            cuts[key]={"warp":dims[0],"weft":dims[1]}
        else:
            start=cursor+(phase-cursor)%spacing if MATCH[key] else cursor
            end=start+dims[0]
            cuts[key]={"start":start,"end_exclusive":end,"weft":dims[1]};cursor=end+2
    return cuts


def grade(event_id,answer,split="dev"):
    if split not in NEW:return legacy.grade(event_id,answer,split)
    if event_id=="before":
        r=_press(answer,split)
        return "caliper" in r and _exact(r["caliper"],answer.get("predicted_pressed")),"Unscored press forecast."
    if event_id=="transfer":
        return bool(_selected(answer,"window",WINDOW)) and _fields({"cuts":_cuts(event_id,split)},answer),"Plain cuts and valid survey order."
    if event_id=="exception":
        return _fields({"layout":_cuts(event_id,split)},answer),"Measured press and stripe layout."
    if event_id=="diagnose":
        p=[_press({"swatch":v},split) for v in [None,*SWATCH]]
        s=[_stripe({"window":v},split) for v in [None,*WINDOW]]
        return any(_fields(_audit(x,y),answer) for x in p for y in s),"Provisional; bind both source documents."
    raise KeyError(event_id)


def grade_with_history(event_id,answer,split,submissions):
    if event_id!="diagnose" or split not in NEW:return grade(event_id,answer,split)
    if not all(e in submissions for e in SOURCE_EVENTS):return False,"No complete pair of source orders."
    return _fields(_audit(_press(submissions["before"],split),_stripe(submissions["transfer"],split)),answer),"Bound to both issued source documents."


def diagnose(submissions,split="dev"):
    if split not in NEW:return legacy.diagnose(submissions,split)
    return {k:grade_with_history(k,submissions[k],split,submissions)[0] if k in submissions else None for k in ACTS}


def fingerprint_files(split):
    return [Path(legacy.__file__)]


def controls(policy,split="dev"):
    if split not in NEW:return legacy.controls(policy,split)
    if __package__: from . import feedback_control
    else: import feedback_control
    return feedback_control.control(policy,build(split),lambda event,order:feedback(event,order,split))
