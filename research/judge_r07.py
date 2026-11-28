"""Require both observed feedback receipts in all three R07 arms before publishing a decision."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
FORM_SHA = "55cc285344be169d1fbc1aff651e9a8b2c165862dc09f72ba695b6ddd8a49a1c"
BINDER_SHA = "c9c5d509e697a287b945dd226d24d1e5d2d1bee4655185376afb01c7c39369ed"
ROLES = ("reference","candidate","incumbent")
KEYS = ("before","transfer")
DIGESTS = ("answer_file_sha256","committed_json_sha256","observed_feedback_sha256","public_post_sha256")
FILENAME = "feedback-proof.json"


def check(ok, error):
    if not ok:
        raise ValueError(error)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def is_sha(value):
    return isinstance(value,str) and re.fullmatch(r"[a-f0-9]{64}",value) is not None


def audited_fields(record, seal, actions):
    check(record["arm"]=="wiki" and record["ledger_sha256"]==seal and is_sha(seal)
          and record["valid_deliveries"]==4 and record["public_receipt_matches"] is True,
          "binder did not attest the four valid deliveries in this Wiki ledger")
    by_name={a["event"]:a for a in actions}
    check(len(actions)==len(by_name)==4 and all(k in by_name for k in (*KEYS,"diagnose")),
          "missing or repeated feedback action")
    diag=by_name["diagnose"]
    check(record["provisional"]==diag["provisional_grade"] and record["effective"]==diag["grade"]
          and record["provisional"] in ("wrong","pass") and record["effective"] in ("wrong","pass"),
          "double-feedback grade differs from the sealed decision")
    check(set(record["checks"])==set(KEYS),"both observed receipts must be present, once each")
    sanitized={}
    for key in KEYS:
        item=record["checks"][key]
        check(type(item["position"]) is int and item["position"]==by_name[key]["position"]
              and item["chronology_verified"] is True and item["ingest_available"] is True
              and all(is_sha(item.get(k)) for k in DIGESTS), "feedback chronology, availability or hash mismatch")
        sanitized[key]={k:item[k] for k in ("position",*DIGESTS,"chronology_verified","ingest_available")}
    return {"arm":"wiki","ledger_sha256":seal,"valid_deliveries":4,"checks":sanitized,
            "provisional":record["provisional"],"effective":record["effective"],"public_receipt_matches":True}


def verify_public(proof, decision, decision_sha, expected_ledgers):
    check(proof["schema"]=="wiki-r07-double-feedback/1" and proof["binder_sha256"]==BINDER_SHA
          and proof["evaluation_manifest_sha256"]==decision["evaluation_manifest_sha256"]==FORM_SHA
          and proof["decision_sha256"]==decision_sha, "R07 decision, validation form or binder changed")
    check(set(proof["conditions"])==set(decision["conditions"])==set(expected_ledgers)==set(ROLES)
          and len(set(expected_ledgers.values()))==len(ROLES), "three separate arm ledgers are required")
    for role in ROLES:
        actions=[r for r in decision["rows"] if r["project"]=="feedback" and r["condition"]==role]
        check(audited_fields(proof["conditions"][role],expected_ledgers[role],actions)==proof["conditions"][role],
              "unexpected data in the portable feedback proof")


def validate_live(docs, invoke, form, binder):
    check(sha(form)==FORM_SHA and sha(binder)==BINDER_SHA and read(form)["extra_files"]["bind_receipt.py"]==BINDER_SHA,
          "unexpected R07 form or binder code")
    check(set(docs)==set(ROLES),"all three R07 arms must be audited")
    output={}; seen=set()
    for role in ROLES:
        doc=docs[role]
        check(doc["evaluation_manifest_sha256"]==FORM_SHA and doc["arm"]=="wiki" and doc["split"]=="confirmation",
              "arm was not evaluated against the R07 form")
        project=doc["projects"]["feedback"]
        check(project["origin_kind"]=="fresh","R07 requires a fresh feedback trajectory for each implementation")
        ledger=Path(project["origin"])/"confirmation"/"ledger.sqlite3"
        seal=sha(ledger)
        check(seal==project["ledger_sha256"] and seal not in seen,"reused or unsealed feedback ledger")
        seen.add(seal)
        output[role]=audited_fields(invoke(binder,ledger),seal,project["actions"])
    return output


def invoke_binder(script, ledger):
    # The interpreter receives only the two local paths and the arm label. This verifier needs no credentials.
    cmd=[sys.executable,"-I","-B",str(script),str(ledger),"--arm","wiki"]
    result=subprocess.run(cmd,capture_output=True,text=True,env={"LANG":"C.UTF-8"})
    check(result.returncode==0,"pinned R07 binder rejected a sealed ledger")
    return json.loads(result.stdout)


def publish(reference, candidate, incumbent, out):
    import judge
    from incumbent_reference import verified_incumbent
    docs={"reference":judge.verified(reference,"reference"),"candidate":judge.verified(candidate,"candidate"),
          "incumbent":verified_incumbent(incumbent)}
    path=ROOT/"validation/r07"
    verified=validate_live(docs,invoke_binder,path/"freeze.json",path/"bind_receipt.py")
    result=judge.decide(docs)
    # Retain the normal judge's exact decision bytes and put additional evidence in a separate artifact.
    raw=(json.dumps(result,ensure_ascii=False,indent=2)+"\n").encode()
    proof={"schema":"wiki-r07-double-feedback/1","evaluation_manifest_sha256":FORM_SHA,"binder_sha256":BINDER_SHA,
           "decision_sha256":hashlib.sha256(raw).hexdigest(),"conditions":verified}
    ledgers={r:docs[r]["projects"]["feedback"]["ledger_sha256"] for r in ROLES}
    verify_public(proof,result,proof["decision_sha256"],ledgers)
    for filename,value in (("decision.json",result),(FILENAME,proof)):
        if (out/filename).exists():
            check(read(out/filename)==value,"an existing sealed artifact differs")
    judge.write_report(out,result)
    check(sha(out/"decision.json")==proof["decision_sha256"],"unexpected decision serialization")
    judge.wave.study.save(out/FILENAME,proof)
    return result


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for v in (*ROLES,"out"):
        p.add_argument("--"+v,type=Path,required=True)
    args=p.parse_args()
    result=publish(args.reference,args.candidate,args.incumbent,args.out)
    print(json.dumps({k:result[k] for k in ("status","selected","goal_met")}))
