"""Export receipt-by-receipt accounting; `verify` uses only the delivered files and Python."""
import argparse
from collections import Counter
import csv
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIELDS = ("receipt_alias", "condition", "arm", "project", "event", "action_position", "phase", "stage_position",
          "origin_kind", "input_tokens", "cached_tokens", "output_tokens", "reasoning_tokens", "upper_nanodollars")
NUMBERS = FIELDS[-5:]
ARMS = ("reference", "candidate", "incumbent")
PROJECTS = ("continuous", "feedback", "travel")
MODEL = "gpt-6-luna"
R07_FORM = "55cc285344be169d1fbc1aff651e9a8b2c165862dc09f72ba695b6ddd8a49a1c"
CODEX = Path("/opt/codex/bin/codex")
HEX = re.compile(r"[0-9a-f]{64}\Z")


def check(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def file_sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def load(path):
    return json.loads(path.read_bytes())


def encode(o):
    return (json.dumps(o, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False)+"\n").encode()


def alias(call):
    # Independent high-entropy run and provider identifiers. Only this one-way digest crosses the boundary.
    ids = [call["call_id"], call["response_id"]]
    check(all(isinstance(i, str) and i for i in ids), "physical receipt lacks its identity")
    return sha(b"wiki-memory/public-receipt/v1\0" + json.dumps(ids, separators=(",",":")).encode())


def receipts(docs):
    for role, doc in docs.items():
        for name, proj in sorted(doc["projects"].items()):
            for action in sorted(proj["actions"], key=lambda a:a["position"]):
                for stage in action["stages"]:
                    for wire in stage["receipts"]:
                        check(wire["actual_model"] == MODEL and all(type(wire[k]) is int for k in NUMBERS),
                              "unknown receipt field or unexpected provider model")
                        yield dict(receipt_alias=alias(wire), condition=role, arm="wiki", project=name,
                                   event=action["event"], action_position=action["position"], phase=stage["phase"],
                                   stage_position=stage["position"], origin_kind=proj["origin_kind"],
                                   **{k:wire[k] for k in NUMBERS})


def csv_bytes(rows):
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode()


def cost(rows):
    c = Counter(requests=0)
    for r in rows:
        c["requests"] += 1
        for k in NUMBERS:
            c[k] += int(r[k])
    return {k:c[k] for k in ("requests", *NUMBERS)}


def amount(rows):
    rows = list(rows)
    return {kind:cost(r for r in rows if r["origin_kind"]==kind) for kind in ("fresh","reused")}


def verify(directory, csv_data=None, provenance=None):
    """Recompute time-independent arithmetic from the package, including per-action and phase sums."""
    decision = load(directory/"decision.json")
    csv_data = (directory/"token-evidence.csv").read_bytes() if csv_data is None else csv_data
    p = load(directory/"provenance.json") if provenance is None else provenance
    check(p["schema"] == "wiki-token-evidence/1" and p["model"] == decision["model"] == MODEL
          and p["validation_manifest_sha256"] == decision["evaluation_manifest_sha256"]
          and p["decision_sha256"] == file_sha(directory/"decision.json")
          and p["per_action_sha256"] == file_sha(directory/"per-action.csv")
          and p["token_evidence_sha256"] == sha(csv_data), "source seals or model mismatch")
    reader = csv.DictReader(io.StringIO(csv_data.decode("utf-8")))
    check(tuple(reader.fieldnames or ())==FIELDS, "unexpected receipt table schema")
    rows = list(reader)
    conditions = decision["conditions"]
    check(set(p["conditions"])==set(conditions) and set(conditions) <= set(ARMS), "unexpected conditions")
    grouped = {}
    aliases = set()
    numeric = ("stage_position","action_position",*NUMBERS)
    for r in rows:
        check(set(r)==set(FIELDS) and HEX.fullmatch(r["receipt_alias"]) and r["receipt_alias"] not in aliases,
              "duplicate or malformed receipt alias")
        aliases.add(r["receipt_alias"])
        check(r["condition"] in conditions and r["arm"]=="wiki" and r["project"] in PROJECTS
              and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", r["event"])
              and r["phase"] in ("solve","ingest") and r["origin_kind"] in ("fresh","reused"), "invalid receipt label")
        for k in numeric:
            check(r[k].isascii() and r[k].isdecimal(), "missing or invalid count")
            r[k]=int(r[k])
        check(r["cached_tokens"] <= r["input_tokens"] and r["reasoning_tokens"] <= r["output_tokens"],
              "token subset exceeds its total")
        check(r["stage_position"]==r["action_position"] if r["phase"]=="solve" else r["stage_position"]<r["action_position"],
              "incorrect stage/action association")
        key=(r["condition"],r["project"],r["event"],r["action_position"],r["phase"])
        grouped.setdefault(key,[]).append(r)
    with (directory/"per-action.csv").open(encoding="utf-8", newline="") as f:
        action_rows = list(csv.DictReader(f))
    check(action_rows==[{k:str(v) for k,v in a.items()} for a in decision["rows"]], "action file differs from decision")
    for a in decision["rows"]:
        for phase in ("solve","ingest"):
            batch=grouped.pop((a["condition"],a["project"],a["event"],a["position"],phase),[])
            check(all(r["origin_kind"]==a["origin_kind"] for r in batch), "receipt origin differs from action")
            sums=cost(batch)
            for k in ("requests","input_tokens","output_tokens","upper_nanodollars"):
                check(sums[k]==a[phase+"_"+k],"receipt does not reconcile to per-action accounting")
    check(not grouped,"receipts without an action")
    for role, stats in conditions.items():
        by_role=[r for r in rows if r["condition"]==role]
        total=cost(by_role)
        actions=[a for a in decision["rows"] if a["condition"]==role]
        check(stats["primary_pass"]==sum(a["grade"]=="pass" and a["primary"] for a in actions)
              and stats["all_pass"]==sum(a["grade"]=="pass" for a in actions)
              and len(actions)==13 and sum(a["primary"] for a in actions)==12, "score/cardinality mismatch")
        check(total["input_tokens"]+total["output_tokens"]==stats["total_tokens"],"condition token sum differs")
        details=p["conditions"][role]
        check(details["by_origin"]==amount(by_role),"origin accounting mismatch")
        for name in PROJECTS:
            source=details["project_sources"][name]
            keys=("sealed_outcomes_sha256","receipts_db_sha256","runtime_freeze_sha256","scenario_sha256")
            check(all(HEX.fullmatch(source[k]) for k in keys) and
                  all(r["origin_kind"]==source["origin_kind"] for r in by_role if r["project"]==name),"source identity mismatch")
        for phase in ("solve","ingest"):
            stats_phase=stats["cost"][phase]
            calc=cost(r for r in by_role if r["phase"]==phase)
            check(all(calc[k]==stats_phase[k] for k in ("requests","input_tokens","output_tokens","upper_nanodollars")),
                  "phase cost mismatch")
            for sub in ("cached_tokens","reasoning_tokens"):
                check(stats_phase[sub+"_covered_requests"]==calc["requests"]
                      and (stats_phase[sub+"_known"] or 0)==calc[sub], "partial token subset coverage")
    if decision["evaluation_manifest_sha256"]==R07_FORM:
        import importlib.util
        spec=importlib.util.spec_from_file_location("portable_r07_feedback",Path(__file__).with_name("judge_r07.py"))
        audit=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(audit)
        sidecar=directory/audit.FILENAME
        check(sidecar.is_file() and p.get("feedback_proof_sha256")==file_sha(sidecar),
              "missing or mismatched R07 double-feedback proof")
        seals={role:p["conditions"][role]["project_sources"]["feedback"]["sealed_outcomes_sha256"] for role in conditions}
        audit.verify_public(load(sidecar),decision,p["decision_sha256"],seals)
    denom=conditions["reference"]["total_tokens"]
    num=conditions["candidate"]["total_tokens"]
    check(denom==decision["original_wiki_tokens"] and num==decision["candidate_tokens"]
          and decision["strict_under_30_percent"]==(10*num<3*denom)
          and decision["goal_met"]==(10*num<3*denom and conditions["candidate"]["primary_pass"]==12),
          "goal decision mismatch")
    rank=lambda name:(conditions[name]["primary_pass"],-conditions[name]["total_tokens"])
    tie_order=[r for r in ("incumbent","reference","candidate") if r in conditions]
    check(decision["selected"]==max(tie_order,key=rank),"accuracy-first selection mismatch")
    return {"conditions":len(conditions),"paired_actions_each":13,"physical_receipts":len(rows),"selected":decision["selected"]}


def metadata(docs, rows, directory):
    binary_hash=file_sha(CODEX)
    version=subprocess.check_output([str(CODEX),"--version"],stderr=subprocess.DEVNULL,text=True).strip()
    check(re.fullmatch(r"codex-cli [0-9][A-Za-z0-9.+-]*",version),"unexpected CLI version format")
    conditions={}
    for role, doc in docs.items():
        sources={}
        for name, project in doc["projects"].items():
            origin=Path(project["origin"])
            freeze=load(origin/"freeze.json")
            check(freeze["files"][str(CODEX)]==binary_hash,"binary differs from the one used by the run")
            db=origin/"receipts.sqlite3"
            wal=Path(str(db)+"-wal")
            check(not wal.exists() or wal.stat().st_size==0,"receipt store still has uncheckpointed writes")
            sources[name]={"origin_kind":project["origin_kind"],"sealed_outcomes_sha256":project["ledger_sha256"],
                           "receipts_db_sha256":file_sha(db),"runtime_freeze_sha256":file_sha(origin/"freeze.json"),
                           "scenario_sha256":sha(json.dumps(project["fingerprint"],sort_keys=True,separators=(",",":")).encode())}
        conditions[role]={"project_sources":sources,"by_origin":amount(r for r in rows if r["condition"]==role)}
    candidate=Path(docs["candidate"]["projects"]["feedback"]["origin"])
    return {"schema":"wiki-token-evidence/1","model":MODEL,"codex_cli_version":version,"codex_binary_sha256":binary_hash,
            "decision_sha256":file_sha(directory/"decision.json"),"per_action_sha256":file_sha(directory/"per-action.csv"),
            "validation_manifest_sha256":docs["candidate"]["evaluation_manifest_sha256"],
            "candidate_wave_wall_seconds":load(candidate/"timing.json")["wall_seconds"],"conditions":conditions,
            "cost_unit":"USD nanodollars upper bound per settled receipt in the original experiment ledger; no invoice.",
            "usage":"The total is input plus output. Cached and reasoning tokens are subsets. The same receipt alias can recur in other rounds when history was reused."}


def write_file(path, data):
    if path.is_file() and path.read_bytes()==data:
        return
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        f.write(data)
    Path(f.name).replace(path)


def export(round_id):
    # Import the private-ledger auditors only for local export. Portable verify has no external imports.
    import judge
    from incumbent_reference import verified_incumbent
    from parent_reference import verified_parent
    check(re.fullmatch(r"r[0-9]+",round_id),"use a round identifier like r01")
    directory=ROOT/"results"/round_id
    frozen=load(directory/"decision.json")
    check(frozen["status"]=="complete","round is not sealed")
    roles=frozen["conditions"]
    docs={role:judge.verified(ROOT/"runs"/(round_id+"-"+role),role) for role in ("reference","candidate")}
    if "incumbent" in roles:
        parent=ROOT/"runs"/(round_id+"-incumbent")
        formats=[(parent/"incumbent.json",verified_incumbent), (parent/"parent.json",verified_parent),
                 (parent/"effective-summary.json",lambda p:judge.verified(p,"incumbent"))]
        matches=[(path,reader) for path,reader in formats if path.is_file()]
        check(len(matches)==1,"missing or ambiguous measured incumbent")
        docs["incumbent"]=matches[0][1](matches[0][0])
    check(judge.decide(docs)==frozen,"decision differs from original physical evidence")
    rows=list(receipts(docs))
    data=csv_bytes(rows)
    p=metadata(docs,rows,directory)
    p["token_evidence_sha256"]=sha(data)
    if frozen["evaluation_manifest_sha256"]==R07_FORM:
        p["feedback_proof_sha256"]=file_sha(directory/"feedback-proof.json")
    stats=verify(directory,data,p)
    write_file(directory/"token-evidence.csv",data)
    write_file(directory/"provenance.json",encode(p))
    check(stats==verify(directory),"written files failed readback")
    return stats


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="command",required=True)
    sub.add_parser("export").add_argument("round")
    sub.add_parser("verify").add_argument("directory",type=Path)
    args=parser.parse_args()
    print(json.dumps(export(args.round) if args.command=="export" else verify(args.directory),sort_keys=True))


if __name__=="__main__":
    main()
