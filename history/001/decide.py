"""Blind, read-only acceptance of a frozen source-wiki candidate. No model or network calls."""
import argparse
from collections import Counter
import contextlib
from decimal import Decimal
import hashlib
import importlib
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
EVAL = HERE.parent / "wiki-eval-fast/release/wiki-memory/eval"
sys.path.insert(0, str(EVAL))
MODEL = "gpt-6-luna"
SCENARIOS = ("continuous", "feedback", "travel")
PHASES = {"solve":"act", "ingest":"write"}
NANO = 10**9


def require(test, message):
    if not test:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_bytes())


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def file_hash(path):
    return digest(path.read_bytes())


@contextlib.contextmanager
def ro(path):
    with contextlib.closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        db.row_factory = sqlite3.Row
        yield db


def completed(root, split):
    if not root:
        return False
    path = root / split
    # This file contains only axis progress. No scenario or response data is opened here.
    return ((path/"ledger.sqlite3.sha256").is_file() and (path/"parallel-status.json").is_file()
            and read(path/"parallel-status.json").get("complete") is True and (root/"timing.json").is_file())


def counts(rows):
    return {"passed":sum(row["status"]=="pass" for row in rows.values()), "graded":len(rows)}


def action_map(summary, db, arm):
    actions = [a for a in summary["actions"] if a["arm"] == arm]
    found = {}
    for a in actions:
        key = (a["scenario"], a["position"], a["event"])
        require(key not in found and a["status"] in ("pass","wrong"), "duplicate or ungraded action")
        metric = a["cost"]["act"]["metrics"]["nonempty_memory_reads"]
        found[key] = {"status":a["status"], "nonempty_memory_reads":
                      metric["total"] if metric["reported_stages"] else None}
    source = {(r[0],r[1],r[2]):r[3] for r in db.execute(
              "SELECT project,pos,event_id,status FROM outcomes WHERE arm=?", (arm,))}
    require(len(found) == 13 and {k:v["status"] for k,v in found.items()} == source
            and {k[0] for k in found} == set(SCENARIOS), "incomplete action keys or changed scores")
    require(summary["primary"]["excludes"] == ["feedback/before"]
            and sum((p,e)==("feedback","before") for p,_,e in found)==1, "primary denominator mismatch")
    return found


def primary(rows):
    return {k:v for k,v in rows.items() if (k[0],k[2]) != ("feedback","before")}


def receipt_cost(root, timing, measurement, summary, arm):
    costs = {}
    groups = (measurement or timing)["costs" if measurement else "cost"][arm]
    for phase, label in PHASES.items():
        item = groups[phase]
        data = summary["arms"][arm]["cost"][label]
        if measurement:
            nano = Decimal(str(item["upper_usd"])) * NANO
            require(nano == int(nano), "historical currency precision mismatch")
            n, ns, local = item["requests"], item["stages"], 0
        else:
            nano = item["upper_nanodollars"]
            ns, local, n = item["model_stages"], item["local_stages"], item["receipts"]
            require(item["unresolved_sends"] == 0 and n == item["requests"]
                    and item["models"] == ([MODEL] if n else []), "unsettled or wrong-model usage")
            with ro(root/"receipts.sqlite3") as db:
                rows = db.execute(
                    "SELECT p.response_id,p.actual_model,p.status,p.input_tokens,p.output_tokens,"
                    "p.upper_nanodollars,r.invocation FROM proxy_calls p LEFT JOIN routing r ON r.stage=p.stage "
                    "WHERE p.arm=? AND p.phase=?",(arm,phase)).fetchall()
            require(all(r["response_id"] and r["actual_model"]==MODEL and r["status"]=="settled"
                        and r["invocation"] for r in rows)
                    and len(rows)==len({r["response_id"] for r in rows})==n
                    and len({r["invocation"] for r in rows})==ns, "receipt coverage mismatch")
            require(all(sum(r[k] for r in rows)==item[k] for k in
                        ("input_tokens","output_tokens","upper_nanodollars")), "receipt sum mismatch")
        require(ns + local == data["adapter_completed"] and
                all(item[k]==(data["metrics"][k]["total"] or 0) for k in ("input_tokens","output_tokens")),
                "usage does not match graded trajectory")
        costs[phase] = {"upper_nanodollars":int(nano),"model_requests":n,"model_stages":ns,
                        "local_adapter_stages":local,"input_tokens":item["input_tokens"],
                        "output_tokens":item["output_tokens"]}
    costs["total_upper_nanodollars"] = sum(costs[p]["upper_nanodollars"] for p in PHASES)
    return costs


def load_arm(root, split, arm, historical=False):
    folder = root / split
    timing = read(root/"timing.json")
    require(timing["status"]=="complete" and timing["model_requested"]==MODEL
            and timing["benchmark"]==f"v2.1/{split}/all", "wave incomplete or protocol/model mismatch")
    ledger = folder/"ledger.sqlite3"
    seal = file_hash(ledger)
    require((folder/"ledger.sqlite3.sha256").read_text().strip()==seal, "ledger checksum mismatch")
    report = read(folder/"summary.json")
    require(report["all_arms_rankable"] and report["split"]==split and not report["through"], "nonfinal summary")
    with ro(ledger) as db:
        cfg = json.loads(db.execute("SELECT body FROM config WHERE id=1").fetchone()[0])
        rows = action_map(report, db, arm)
    freeze = {} if historical else read(root/"freeze.json")
    if freeze:
        require(freeze["model"]==MODEL and freeze["split"]==split and freeze["scenario"]=="all"
                and freeze["host"]==cfg["adapter"]==timing["host"] and freeze["grader_sha256"]==cfg["runner"]
                and freeze["stages_sha256"]==cfg["stages"] and freeze["scenario_fingerprints"]==cfg["scenarios"],
                "wave freeze does not match its ledger")
    measurement = read(root/"measurement.json") if historical else None
    if measurement:
        require(measurement["model"]==MODEL and measurement["host"]=="Codex CLI" and
                measurement["benchmark"]==timing["benchmark"], "historical baseline identity mismatch")
    chosen = measurement or timing
    for group, vals in (("scores",rows),("primary",primary(rows))):
        require(Counter(v["status"] for v in vals.values())==Counter(chosen[group][arm]),
                "reported score inconsistent with sealed artifact outcomes")
    return {"rows":rows,"costs":receipt_cost(root,timing,measurement,report,arm),"seal":seal,"cfg":cfg,
            "freeze":freeze,"cost_source":"sealed dev measurement / settled receipt upper estimate"
            if historical else "per-wave settled receipts / upper estimate"}


def compare(candidate, baseline):
    rows, ref = candidate["rows"], baseline["rows"]
    require(set(rows)==set(ref), "unpaired actions")
    require(all(candidate["cfg"][k]==baseline["cfg"][k] for k in ("protocol","split","runner","stages","scenarios")),
            "candidate and reference used different tasks or scorer")
    per = []
    for key in sorted(rows):
        current, old = rows[key]["status"], ref[key]["status"]
        change = "gain" if (old,current)==("wrong","pass") else "loss" if (old,current)==("pass","wrong") else "same"
        per.append({"scenario":key[0],"position":key[1],"event":key[2],"baseline":old,"candidate":current,
                    "change":change,"primary":(key[0],key[2])!=("feedback","before"),
                    "baseline_nonempty_reads":ref[key]["nonempty_memory_reads"],
                    "candidate_nonempty_reads":rows[key]["nonempty_memory_reads"]})
    old, new = baseline["costs"], candidate["costs"]
    write_ref, write_new = old["ingest"]["upper_nanodollars"], new["ingest"]["upper_nanodollars"]
    require(write_ref > 0, "maintenance saving has no positive reference")
    checks = {"primary_at_least_tied":counts(primary(rows))["passed"]>=counts(primary(ref))["passed"],
              "maintenance_reduced_at_least_20_percent":5*write_new<=4*write_ref,
              "total_cost_strictly_lower":new["total_upper_nanodollars"]<old["total_upper_nanodollars"]}
    return {"candidate":{"all":counts(rows),"primary":counts(primary(rows)),"costs":new,"ledger_sha256":candidate["seal"]},
            "baseline":{"all":counts(ref),"primary":counts(primary(ref)),"costs":old,"ledger_sha256":baseline["seal"]},
            "checks":checks,"maintenance_saved_fraction":1-write_new/write_ref,
            "gains":sum(r["change"]=="gain" for r in per),"losses":sum(r["change"]=="loss" for r in per),
            "pairs":per}


def control(candidate, other):
    require(candidate["rows"].keys()==other["rows"].keys(), "unpaired control")
    return {"all":counts(other["rows"]),"primary":counts(primary(other["rows"])),"costs":other["costs"],
            "pairs":[{"scenario":key[0],"position":key[1],"event":key[2],"candidate":value["status"],
                      "control":other["rows"][key]["status"]} for key,value in sorted(candidate["rows"].items())]}

def links(data):
    import re
    return [a or b for a,b in re.findall(r"\[\[([^|\]\n]+)(?:\|[^\]\n]*)?\]\]|\[[^\]\n]*\]\(([^)\s]+)\)",
                                         data.decode("utf-8"))]


def snapshot_rows(blob, originals):
    prefix = "source-archive/originals/"
    catalog = "source-archive/catalog.md"
    names = [f"{prefix}{i:06d}-{key}.md" for i,key in enumerate(originals,1)]
    expected = dict(zip(names, originals.values()))
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        members = [m.filename for m in z.infolist() if not m.is_dir()]
        require(len(members)==len(set(members)), "ambiguous paths in memory snapshot")
        files = {name:z.read(name) for name in members}
    require({n for n in files if n.startswith(prefix)}==set(expected), "missing, extra or duplicate archived source")
    require(all(files[n]==b for n,b in expected.items()), "archive source bytes changed")
    require(catalog in files and "INDEX.md" in files and catalog[:-3] in links(files["INDEX.md"]),
            "source catalog is unreachable from project index")
    require(links(files[catalog])==[n[:-3] for n in names], "catalog does not link the exact ordered sources")
    return {k:digest(v) for k,v in files.items()}


def audit_project(db, name, events):
    last = max(i for i,e in enumerate(events,1) if e["kind"]=="act")
    stages = db.execute("SELECT ordinal,status,snapshot FROM stages WHERE task=? AND arm='wiki' AND phase='ingest' "
                        "ORDER BY ordinal",(name,)).fetchall()
    require([r[0] for r in stages]==list(range(1,last)), "expected one snapshot after each public observation")
    originals, records, signatures = {}, [], []
    for pos, status, blob in stages:
        require(status=="ok" and blob, "missing committed archive snapshot")
        if events[pos-1]["kind"]=="observe":
            source = events[pos-1]["text"].encode("utf-8")
        else:
            post = db.execute("SELECT body FROM public_posts WHERE project=? AND arm='wiki' AND pos=?",
                              (name,pos)).fetchone()
            require(post is not None, "missing candidate's own public feedback packet")
            source = post[0].encode("utf-8")
        sha = digest(source)
        originals.setdefault(sha,source)
        files = snapshot_rows(blob, originals)
        signatures.append((sha, tuple(sorted(files.items()))))
        records.append({"position":pos, "kind":events[pos-1]["kind"], "source_sha256":sha,
                        "source_bytes":len(source), "sources_retained":len(originals)})
    return {"ingests_verified":len(records),"public_bytes_verified":sum(r["source_bytes"] for r in records),
            "unique_sources":len(originals),"sources":records}, signatures


def archive_gate(root, split, arm):
    verified, signatures, errors = {}, [], {}
    with ro(root/split/"ledger.sqlite3") as db:
        for name in SCENARIOS:
            module = importlib.import_module("episodes."+name)
            events = module.build(split)
            fp = arm["cfg"]["scenarios"][name]
            import run_eval
            require(digest(run_eval.dump(events).encode())==fp["events"] and file_hash(Path(module.__file__))==fp["module"],
                    "public source generator differs from frozen run")
            try:
                verified[name], keys = audit_project(db,name,events)
                signatures.extend(keys)
            except (ValueError, KeyError, zipfile.BadZipFile) as exc:
                errors[name] = str(exc)
    with ro(root/"receipts.sqlite3") as db:
        observed = [(r[0],tuple(sorted(json.loads(r[1]).items()))) for r in db.execute(
                    "SELECT history_sha,memory_after FROM invocations WHERE arm='wiki' AND phase='ingest' AND status='ok'")]
    reconciled = Counter(signatures)==Counter(observed)
    return {"pass":not errors and reconciled, "receipt_history_and_snapshot_match":reconciled,
            "scenarios":verified, "errors":errors}


def decision(args):
    paths = {"dev":(args.baseline_dev,args.candidate_dev),
             "confirmation":(args.baseline_confirmation,args.candidate_confirmation)}
    result = {"decision":"pending","default":"baseline","model":MODEL,"splits":{},"reasons":[],
              "cost_unit":"nanodollars, frozen upper estimate applied to settled usage; not provider invoice",
              "read_diagnostic":"nonempty reads count any returned memory. Specific evidence acquisition and use "
                                "require replaying the recorded sequence; an aggregate read cannot establish either."}
    readiness = {s:all(completed(p,s) for p in pair) for s,pair in paths.items()}
    identity, legacy_hash, reference_adapter = {}, None, None
    for split,(base_path,candidate_path) in paths.items():
        if not readiness[split] or (split=="confirmation" and not readiness["dev"]):
            result["reasons"].append(split+": incomplete formal wave")
            continue
        try:
            require(all(read(p/"timing.json").get("status")=="complete" for p in (base_path,candidate_path)),
                    "wave receipt reconciliation not complete")
            ref = load_arm(base_path,split,"wiki",historical=split=="dev")
            cand = load_arm(candidate_path,split,"wiki")
            if split=="dev":
                legacy_hash=ref["seal"]
                original=read(base_path/"timing.json")["file_sha256"]
                reference_adapter=original["codex_adapter.py"]
            else:
                base_freeze=ref["freeze"]
                require(base_freeze["files"].get(base_freeze["candidate"])==reference_adapter
                        and base_freeze["baseline"]["ledger_sha256"]==legacy_hash,
                        "confirmation reference differs from the verified dev baseline adapter")
            require(legacy_hash and cand["freeze"]["baseline"]["ledger_sha256"]==legacy_hash,
                    "candidate is bound to another historical baseline")
            identity[split]=(cand["freeze"]["candidate"],cand["freeze"]["files"])
            axis = compare(cand,ref)
            axis["archive"] = archive_gate(candidate_path,split,cand)
            axis["checks"]["verbatim_archive_complete"] = axis["archive"]["pass"]
            axis["controls"] = {}
            if split=="dev":
                for label in ("raw","none"):
                    axis["controls"][label] = control(cand,load_arm(base_path,split,label,historical=True))
            elif args.raw_confirmation:
                try:
                    require(completed(args.raw_confirmation,split), "unsealed optional raw wave")
                    raw = load_arm(args.raw_confirmation,split,"raw")
                    require(cand["cfg"]["scenarios"]==raw["cfg"]["scenarios"],"raw input mismatch")
                    axis["controls"]["raw"] = control(cand,raw)
                except (OSError,ValueError,KeyError,sqlite3.Error) as exc:
                    axis["controls"]["raw"] = {"status":"unavailable","reason":str(exc)}
            result["splits"][split] = axis
        except (OSError,TypeError, ValueError,KeyError,sqlite3.Error,zipfile.BadZipFile) as exc:
            result["reasons"].append(split+": "+str(exc))
    if len(result["splits"])==2:
        if identity["dev"]!=identity["confirmation"]:
            result["reasons"].append("candidate implementation differed between splits")
        else:
            failed=[f"{s}/{k}" for s,axis in result["splits"].items() for k,passed in axis["checks"].items() if not passed]
            result["reasons"].extend(failed)
            result["decision"]="retain_baseline" if failed else "keep_candidate"
            if not failed:
                result["default"]="candidate_next_experiment"
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for param in ("baseline-dev","candidate-dev","baseline-confirmation","candidate-confirmation","raw-confirmation"):
        parser.add_argument("--"+param,type=Path,required=param!="raw-confirmation")
    parser.add_argument("--out",type=Path,required=True)
    args=parser.parse_args()
    doc=decision(args)
    for split,info in doc["splits"].items():
        def format_arm(arm):
            v=info[arm]
            return f'{v["primary"]["passed"]}/{v["primary"]["graded"]}, '+f'${v["costs"]["total_upper_nanodollars"]/NANO:.6f}'
        print(f"{split} 原版 {format_arm('baseline')}，候选 {format_arm('candidate')}，"
              f"维护费用变化 {-100*info['maintenance_saved_fraction']:+.1f}%")
    print(doc["decision"], *doc["reasons"], sep="\n")
    args.out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile("w",dir=args.out.parent,encoding="utf-8",delete=False) as f:
        json.dump(doc,f,ensure_ascii=False,indent=2,allow_nan=False)
        f.write("\n")
    os.replace(f.name,args.out)
    return int(doc["decision"]=="pending")


if __name__=="__main__":
    raise SystemExit(main())
