"""R05 final same-arm source check. JSON output contains aggregate dispositions, never deliverables."""
import argparse
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parent / "eval"
sys.path.insert(0,str(ROOT))
from episodes import feedback
from episodes.run import v1


def audit(ledger, arm):
    path = Path(ledger).resolve()
    checksum = path.with_name(path.name + ".sha256")
    if not checksum.is_file() or checksum.read_text().strip() != hashlib.sha256(path.read_bytes()).hexdigest():
        raise ValueError("expected the sealed runner ledger and matching checksum")
    with sqlite3.connect(path.as_uri()+"?mode=ro", uri=True) as db:
        cfg = json.loads(db.execute("SELECT body FROM config WHERE id=1").fetchone()[0])
        scenario = cfg["scenarios"].get("feedback")
        events = feedback.build("confirmation")
        if (cfg["split"] != "confirmation" or arm not in cfg["arms"] or not scenario or
            scenario["module"] != v1.digest(Path(feedback.__file__)) or
            scenario["events"] != hashlib.sha256(v1.dump(events).encode()).hexdigest() or
            scenario["extra_sha256"] != [v1.digest(fp) for fp in feedback.fingerprint_files("confirmation")]):
            raise ValueError("this ledger does not identify the frozen R05 confirmation feedback arm")
        rows = db.execute("SELECT event_id,status,answer FROM outcomes WHERE project='feedback' AND arm=? ORDER BY pos",(arm,)).fetchall()
        if [r[0] for r in rows] != list(feedback.ACTS) or any(status not in ("pass","wrong") for _,status,_ in rows):
            raise ValueError("incomplete or ungraded trajectory")
        submissions = {key:json.loads(answer) for key,_,answer in rows}
        post = db.execute("SELECT p.body FROM public_posts p JOIN outcomes o USING(project,arm,pos) WHERE "
                          "p.project='feedback' AND p.arm=? AND o.event_id='before'",(arm,)).fetchone()
        if not post:
            raise ValueError("missing the same arm's public response")
        saved = json.loads(post[0])
        issued = json.loads(feedback.feedback("before",submissions["before"],"confirmation"))
        if (v1.dump(saved["own_submission"]) != v1.dump(submissions["before"]) or
                v1.dump(json.loads(saved["observed_feedback"])) != v1.dump(issued)):
            raise ValueError("commissioning submission/receipt mismatch")
        bound, _ = feedback.grade_with_history("diagnose",submissions["diagnose"],"confirmation",submissions)
        return {"arm":arm,"event":"diagnose","provisional":rows[-1][1],"effective":"pass" if bound else "wrong",
                "public_receipt_matches":True,"valid_deliveries":len(rows)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger",type=Path)
    parser.add_argument("--arm",default="wiki")
    args = parser.parse_args()
    print(json.dumps(audit(args.ledger,args.arm),sort_keys=True))
