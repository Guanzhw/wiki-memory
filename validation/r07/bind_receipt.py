"""Audit both public post boundaries in a sealed R07 trajectory. Prints digests and dispositions only."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import sys
import zipfile

ROOT=Path(__file__).resolve().parent/"eval"
sys.path.insert(0,str(ROOT))
from episodes import feedback
from episodes.run import v1,unique_fields,valid_number

def sha(buf):return hashlib.sha256(buf).hexdigest()

def exact(blob):
    return json.loads(blob,object_pairs_hook=unique_fields,parse_constant=valid_number)

def require(ok,reason):
    if not ok:raise ValueError(reason)


def audit(path,arm):
    ledger=Path(path).resolve()
    sidecar=ledger.with_name(ledger.name+".sha256")
    digest=sha(ledger.read_bytes())
    require(sidecar.is_file() and sidecar.read_text().strip()==digest,"sealed ledger required")
    events=feedback.build("confirmation")
    with sqlite3.connect(ledger.as_uri()+"?mode=ro",uri=True) as db:
        db.row_factory=sqlite3.Row
        cfg=exact(db.execute("SELECT body FROM config WHERE id=1").fetchone()[0])
        scenario=cfg.get("scenarios",{}).get("feedback",{})
        require(cfg["split"]=="confirmation" and arm in cfg["arms"] and
                scenario.get("module")==v1.digest(Path(feedback.__file__)) and
                scenario.get("events")==sha(v1.dump(events).encode()) and
                scenario.get("extra_sha256")==[v1.digest(p) for p in feedback.fingerprint_files("confirmation")],
                "R07 or arm fingerprint mismatch")
        outcomes=db.execute("SELECT * FROM outcomes WHERE project='feedback' AND arm=? ORDER BY pos",(arm,)).fetchall()
        require([r["event_id"] for r in outcomes]==list(feedback.ACTS) and
                all(r["status"] in ("pass","wrong") and r["answer"] is not None for r in outcomes),"incomplete valid trajectory")
        submissions={r["event_id"]:exact(r["answer"]) for r in outcomes}
        checks={}
        for idx,r in enumerate(outcomes):
            if r["event_id"] not in feedback.SOURCE_EVENTS:continue
            pos,tag=r["pos"],r["event_id"]
            e=events[pos-1];require(e["id"]==tag,"incorrect source event ordinal")
            post=db.execute("SELECT * FROM public_posts WHERE project='feedback' AND arm=? AND pos=?",(arm,pos)).fetchone()
            require(post is not None,"missing "+tag+" public post")
            issued=feedback.feedback(tag,submissions[tag],"confirmation")
            expected={"past_task":e["prompt"],"past_inputs":e["inputs"],"own_submission":submissions[tag],"observed_feedback":issued}
            require(post["body"]==v1.dump(expected),"same-arm public evidence differs for "+tag)
            def stage(phase,num):
                row=db.execute("SELECT * FROM stages WHERE task='feedback' AND arm=? AND phase=? AND ordinal=?",(arm,phase,num)).fetchone()
                require(row is not None and row["status"]=="ok" and row["snapshot"] is not None,"missing successful stage")
                return row
            solve=stage("solve",pos);next_solve=stage("solve",outcomes[idx+1]["pos"])
            with zipfile.ZipFile(io.BytesIO(solve["snapshot"])) as archive:
                require(archive.namelist().count("answer.json")==1,"source deliverable archive ambiguous")
                actual=archive.read("answer.json")
            require(v1.dump(exact(actual))==r["answer"],"original solve artifact differs")
            require(solve["started"]<=r["graded_at"]<=post["recorded_at"]<=next_solve["started"],"post is out of order")
            if arm!="none":
                ingest=stage("ingest",pos)
                require(post["recorded_at"]<=ingest["started"]<=next_solve["started"],"ingest chronology differs")
                req=exact(ingest["request"]);trace=exact(ingest["observation"])
                require(req["phase"]=="ingest" and req["history_file"]=="session.txt" and
                        trace["history_bytes_available"]==len(post["body"].encode()),"incorrect history boundary")
            checks[tag]={"position":pos,"answer_file_sha256":sha(actual),"committed_json_sha256":sha(r["answer"].encode()),
                         "observed_feedback_sha256":sha(issued.encode()),"public_post_sha256":sha(post["body"].encode()),
                         "chronology_verified":True,"ingest_available":arm!="none"}
        require(tuple(checks)==feedback.SOURCE_EVENTS,"did not check both public receipts")
        passed,_=feedback.grade_with_history("diagnose",submissions["diagnose"],"confirmation",submissions)
        return {"arm":arm,"ledger_sha256":digest,"valid_deliveries":4,"checks":checks,"provisional":outcomes[-1]["status"],
                "effective":"pass" if passed else "wrong","public_receipt_matches":True}

if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("ledger",type=Path);ap.add_argument("--arm",default="wiki")
    a=ap.parse_args();print(json.dumps(audit(a.ledger,a.arm),sort_keys=True,indent=2))
