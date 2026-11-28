"""One fixed development feedback post, two memory mechanisms, four independent readers."""
import argparse
import contextlib
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import sqlite3
import sys
import tempfile
import threading
import time
import zipfile

import study
from episodes import feedback, run
import run_eval as v1

HERE = Path(__file__).resolve().parent
DONOR = HERE / "runs/001-source-wiki/dev-candidate"
WRITERS = {"v1":HERE/"candidates/source_wiki/adapter.py","v2":HERE/"candidates/feedback_wiki/adapter.py"}
READERS = ((1,"v1"),(1,"v2"),(2,"v2"),(2,"v1"))
MODEL=study.MODEL


def sha(data):
    return hashlib.sha256(data).hexdigest()


def zip_tree(blob):
    """ZIP timestamps need not match. File bytes and directory membership must."""
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        out={}
        for entry in z.infolist():
            name=entry.filename.rstrip("/")
            if (not name or PurePosixPath(name).is_absolute() or ".." in PurePosixPath(name).parts
                    or name in out or entry.external_attr>>28==10):
                raise ValueError("unsafe or duplicate snapshot member")
            out[name]=None if entry.is_dir() else sha(z.read(entry))
    return out


def encoded_tree(blob):
    return sha(study.packed(zip_tree(blob)).encode())


def source(donor):
    meta=study.read(donor/"freeze.json")
    if (meta["split"]!="dev" or meta["transport"]!="original-prepaid-api" or meta["model"]!=MODEL
            or Path(meta["candidate"])!=WRITERS["v1"]):
        raise ValueError("expected the frozen round-1 development candidate")
    for s in ("adapter.py","source_wiki.py"):
        path=WRITERS["v1"].parent/s
        if meta["files"][str(path)]!=study.digest(path):
            raise ValueError("round-1 candidate implementation changed")
    if study.read(donor/"timing.json")["status"]!="complete":
        raise ValueError("round-1 donor incomplete")
    dev=donor/"dev"
    ledger=dev/"ledger.sqlite3"
    digest=study.digest(ledger)
    if digest!=(dev/"ledger.sqlite3.sha256").read_text().strip():
        raise ValueError("donor seal mismatch")
    # This recalculates receipt coverage for the donor only; no holdout file or prompt is opened.
    timing=study.read(donor/"timing.json")
    if study.summarize(donor,meta,timing["wall_seconds"])!=timing:
        raise ValueError("donor receipt coverage does not reconcile")
    events=feedback.build("dev")
    if [e.get("id") for e in events[1:3]]!=["before","transfer"]:
        raise ValueError("unexpected fixed dev event sequence")
    with study.db_at(ledger,True) as db:
        def captured(phase,pos):
            row=db.execute("SELECT status,snapshot,request FROM stages WHERE task='feedback' AND arm='wiki' AND phase=? AND ordinal=?",
                           (phase,pos)).fetchone()
            if row is None or row["status"]!="ok":raise ValueError("missing official donor stage")
            return row["snapshot"],json.loads(row["request"])
        initial,_=captured("ingest",1)
        final,ingest_packet=captured("ingest",2)
        submitted,_=captured("solve",2)
        solved_work,read_packet=captured("solve",3)
        post=db.execute("SELECT body FROM public_posts WHERE project='feedback' AND arm='wiki' AND pos=2").fetchone()[0]
    # Verify the late feedback is the actual public result of this particular pilot submission.
    with zipfile.ZipFile(io.BytesIO(submitted)) as z:
        own=json.loads(z.read("answer.json"))
    body=json.loads(post)
    expected={"past_task":events[1]["prompt"],"past_inputs":events[1]["inputs"],"own_submission":own,
              "observed_feedback":feedback.feedback("before",own,"dev")}
    if body!=expected or not body["observed_feedback"]:
        raise ValueError("post differs from the actual public first-order feedback")
    event=events[2]
    prompt=event["prompt"]+"\nWrite the requested JSON to answer.json in the work directory."
    case={"prompt":prompt,"inputs":event["inputs"]}
    # Inspect only the public working files, never the donor's later answer.
    public={n:sha(v.encode()) for n,v in case["inputs"].items()}
    with zipfile.ZipFile(io.BytesIO(solved_work)) as z:
        if {n:sha(z.read(n)) for n in z.namelist() if n in public}!=public:
            raise ValueError("transfer public work tree differs from original")
    if read_packet["prompt"]!=prompt or read_packet["index"]!="memory/INDEX.md":
        raise ValueError("transfer packet differs from official donor")
    provenance={"donor_path":str(donor),"donor_ledger_sha256":digest,"donor_freeze_sha256":study.digest(donor/"freeze.json"),
                "pre_ingest_memory_sha256":encoded_tree(initial),"v1_post_ingest_memory_sha256":encoded_tree(final),
                "post_bytes":len(post.encode()),"post_sha256":sha(post.encode()),"ingest_packet_sha256":sha(v1.dump(ingest_packet).encode()),
                "reader_packet_sha256":sha(v1.dump(read_packet).encode()),"work_sha256":public,"event":"transfer","position":3}
    return provenance, initial, final, post, case, event


def frozen(provenance, offline):
    paths=[Path(__file__),Path(study.__file__), Path(run.__file__),Path(v1.__file__),Path(feedback.__file__),
           *WRITERS.values(),WRITERS["v1"].parent/"source_wiki.py",
           *(study.FAST/n for n in ("codex_adapter.py","codex_surface.py","codex_tools.py",
                                     "release/wiki-memory/wiki.py","governed_proxy.py","budget.py","calibrated-holds.json"))]
    return {"protocol":"matched-development-feedback/1","model":MODEL,"split":"dev","source":provenance,
            "writer_order":["v1","v2"],"reader_order":[list(x) for x in READERS],
            "route":"loopback-fixture" if offline else "original-prepaid",
            "dependencies":{str(p):study.digest(p) for p in paths}}


def proof(slot, paid, provenance, phase, previous, output, metrics, live):
    with study.db_at(slot/"receipts.sqlite3",True) as db:
        inv=db.execute("SELECT * FROM invocations").fetchall()
        wires=[dict(x) for x in db.execute("SELECT p.*,m.invocation FROM proxy_calls p "
                        "LEFT JOIN routing m ON p.stage=m.stage ORDER BY p.started,p.call_id")]
    docs=[study.read(p) for p in (slot/"stage-evidence").glob("*.json")]
    if len(inv)!=1 or len(docs)!=1 or inv[0]["status"]!="ok" or json.loads(inv[0]["metrics"])!=metrics:
        raise ValueError("missing unique successful adapter invocation and proof")
    stage=inv[0];doc=docs[0]; receipt_ids=doc.get("receipt_ids",[])
    initial={n:h for n,h in zip_tree(previous).items() if h is not None}
    public=provenance["work_sha256"] if phase=="solve" else {}
    expected_packet=provenance["reader_packet_sha256" if phase=="solve" else "ingest_packet_sha256"]
    if (stage["phase"]!=phase or stage["arm"]!="wiki" or stage["packet_sha"]!=expected_packet
            or json.loads(stage["memory_before"])!=initial or json.loads(stage["work_before"])!=public
            or stage["history_sha"]!=(provenance["post_sha256"] if phase=="ingest" else None)
            or doc.get("status")!="ok" or doc.get("exit")!=0 or doc.get("arm")!="wiki" or doc.get("phase")!=phase):
        raise ValueError("staged materials or receipts differ from frozen inputs")
    if phase=="solve" and json.loads(stage["memory_after"])!=initial:
        raise ValueError("reader changed its frozen memory")
    if phase=="ingest":
        evidence=doc.get("source_wiki",{})
        files={n:h for n,h in zip_tree(output).items() if h is not None}
        if (evidence.get("source_sha256")!=provenance["post_sha256"] or evidence.get("kind")!="own_submission"
                or files.get(evidence.get("source_path"))!=provenance["post_sha256"]
                or json.loads(stage["memory_after"])!=files):
            raise ValueError("source is not a verbatim copy of the shared post")
        if paid and (evidence.get("maintenance_trigger")!="observed_feedback" or not evidence.get("committed")):
            raise ValueError("no verified feedback-triggered curator")
    if paid:
        if not wires or len(set(receipt_ids))!=len(wires) or set(receipt_ids)!={r["call_id"] for r in wires}:
            raise ValueError("missing unique provider call receipts")
        if any(r["status"]!="settled" or r["actual_model"]!=MODEL or not r["response_id"]
               or r["stage"]!=doc["stage"] or r["invocation"]!=stage["id"] for r in wires) or doc.get("model")!=MODEL:
            raise ValueError("unverified provider or stage identity")
        if live:
            with study.db_at(study.FAST/"budget.sqlite3",True) as db:
                for r in wires:
                    val=db.execute("SELECT status,model,response_id,actual_input,actual_output,cost_nanos FROM sends WHERE id=?",
                                   (r["call_id"],)).fetchone()
                    if not val or tuple(val)!=("settled",MODEL,r["response_id"],r["input_tokens"],r["output_tokens"],r["upper_nanodollars"]):
                        raise ValueError("receipt conflicts with the shared prepaid ledger")
    elif wires or receipt_ids or doc.get("executor")!="source_archive" or doc.get("model") is not None or any(metrics.values()):
        raise ValueError("expected an exclusively local V1 archive")
    usage={k:sum(r[k] for r in wires) for k in ("input_tokens","output_tokens","upper_nanodollars")}
    if any(metrics[k]!=usage[k] for k in ("input_tokens","output_tokens")):
        raise ValueError("stage and receipt token count differ")
    return {**usage,"requests":len(wires),"model_sessions":int(paid),"local_archives":int(not paid),
            "nonempty_memory_reads":metrics["nonempty_memory_reads"],"calls":receipt_ids,
            "stage":doc["stage"],"started":stage["entered"],"ended":stage["ended"],
            "receipt_models":sorted({r["actual_model"] for r in wires})}


class NoInference:
    def count(self,*args):
        raise RuntimeError("Local V1 archive unexpectedly requested inference")


def stage(slot, version, phase, previous, source_data, runtime, mode):
    provenance,_,required_final,post,case,event=source_data
    slot.mkdir(parents=True,exist_ok=True)
    evidence=slot/"stage-evidence";evidence.mkdir(exist_ok=True)
    config={"adapter_args":["--evidence-dir",str(evidence)],"adapter":str(WRITERS[version]),
            "phase":phase,"input_memory_sha256":encoded_tree(previous)}
    freeze=slot/"freeze.json"
    if freeze.exists() and study.read(freeze)!=config:raise ValueError("slot freeze changed")
    if not freeze.exists():study.save(freeze,config)
    key=(slot.name,"wiki",phase,2 if phase=="ingest" else 3)
    with contextlib.closing(sqlite3.connect(slot/"ledger.sqlite3")) as db:
        db.executescript(v1.SCHEMA+run.SCHEMA)
        prior=v1.status_of(db,key)
        if prior is None:
            from budget import CapacityBusy
            provider,budget=runtime()
            server=study.serve(slot,provider,budget,CapacityBusy)
            th=threading.Thread(target=server.serve_forever,daemon=True);th.start()
            from unittest.mock import patch
            try:
                env={"WIKI_EVAL_PROXY_URL":f"http://127.0.0.1:{server.server_port}","WIKI_EVAL_LOCAL_TOKEN":"stage-wrapper-replaces-token"}
                with patch.dict(os.environ,env):
                    argv=[str(study.PYTHON),"-B",str(Path(study.__file__)),"_stage","--out",str(slot),"--adapter",str(WRITERS[version])]
                    prior=v1.run_stage(db,key,argv,list(env),post if phase=="ingest" else None,
                                       previous,case if phase=="solve" else {},run.PublicTask)
            finally:
                server.shutdown();server.server_close();th.join()
        status,blob,problem=prior
        if status!="ok":
            raise RuntimeError(f"{slot.name} status={status}; checkpoint preserved without replay ({problem or 'unresolved'})")
        metrics=json.loads(db.execute("SELECT metrics FROM stages WHERE task=? AND arm=? AND phase=? AND ordinal=?",key).fetchone()[0])
        paid=phase=="solve" or version=="v2"
        p=proof(slot,paid,provenance,phase,previous,blob,metrics,live=mode=="original-prepaid")
        record={"condition":version,"phase":phase,"slot":slot.name,"input_memory_sha256":encoded_tree(previous),
                "output_tree_sha256":encoded_tree(blob),"spend":p}
        if version=="v1" and phase=="ingest" and zip_tree(blob)!=zip_tree(required_final):
            raise ValueError("V1 did not exactly reproduce original donor's files and directories")
        if phase=="solve":
            # The original v2.1 scorer is reached only after verified receipt reconciliation.
            score,answer=run.commit_score(db,slot.name,"wiki",3,event,blob,feedback,"dev")
            record.update(grade=score,answer=json.loads(answer) if answer is not None else None)
            if score=="grader_error":raise RuntimeError("original evaluator failed")
        study.save(slot/"verified.json",record)
        return record,blob


def command(args,offline=None):
    donor=args.donor.resolve();out=args.out.resolve()
    src=source(donor)
    cfg=frozen(src[0],offline is not None)
    if not out.exists():
        if args.resume:raise ValueError("resume requires an existing probe")
        out.mkdir(parents=True)
    with (out/"probe.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        cf=out/"freeze.json"
        if cf.exists():
            if study.read(cf)!=cfg: raise ValueError("frozen source, protocol or dependencies changed")
            if not (args.resume or args.prepare or (out/"prepared.json").exists() and not (out/"formal-start.json").exists()):
                raise ValueError("existing probe: use --resume")
        else:
            if set(out.iterdir())!={out/"probe.lock"}:raise ValueError("unrelated output")
            study.save(cf,cfg)
        memory={}; records=[]; live_budget=None
        def real():
            nonlocal live_budget
            if offline:return offline
            from budget import Budget
            from governed_proxy import OpenAI
            if not os.environ.get("OPENAI_API_KEY"):raise ValueError("original prepaid provider unavailable")
            if live_budget is None:live_budget=Budget()
            return OpenAI(os.environ["OPENAI_API_KEY"]), live_budget
        try:
            rec,memory["v1"]=stage(out/"write-v1","v1","ingest",src[1],src,lambda:(NoInference(),None),cfg["route"])
            records.append(rec)
            prepared={"source":src[0],"v1_reproduced":True,"v1_spend":rec["spend"],"route":cfg["route"]}
            study.save(out/"prepared.json",prepared)
            if args.prepare:
                return prepared
            if not (out/"formal-start.json").exists():study.save(out/"formal-start.json",{"started":time.time()})
            rec,memory["v2"]=stage(out/"write-v2","v2","ingest",src[1],src,real,cfg["route"])
            records.append(rec)
            for repetition,version in READERS:
                rec,_=stage(out/f"read-{repetition}-{version}",version,"solve",memory[version],src,real,cfg["route"])
                records.append(rec)
            all_calls=[c for r in records for c in r["spend"]["calls"]]
            if len(set(all_calls))!=len(all_calls) or len({r["spend"]["stage"] for r in records})!=6:
                raise ValueError("duplicate reader/writer session or receipt")
            result={"completed":True,"route":cfg["route"],"scope":"fixed dev feedback/transfer, single donor, two paired reader repeats",
                    "source":src[0],"ordered_slots":records,"by_condition":{}}
            for version in WRITERS:
                result["by_condition"][version]={}
                for ph in ("ingest","solve"):
                    seq=[r for r in records if r["condition"]==version and r["phase"]==ph]
                    vals={k:sum(r["spend"][k] for r in seq) for k in ("requests","model_sessions","local_archives","input_tokens","output_tokens","upper_nanodollars","nonempty_memory_reads")}
                    if ph=="solve":vals["grades"]=[r["grade"] for r in seq]
                    result["by_condition"][version][ph]=vals
            study.save(out/"matched.json",result)
            return result
        finally:
            if live_budget is not None:live_budget.close()


def parser():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",type=Path,required=True);p.add_argument("--donor",type=Path,default=DONOR)
    p.add_argument("--prepare",action="store_true");p.add_argument("--resume",action="store_true")
    return p


if __name__=="__main__":
    try:
        result=command(parser().parse_args())
        print(json.dumps({k:v for k,v in result.items() if k not in ("source","ordered_slots")},ensure_ascii=False))
    except (OSError,RuntimeError,ValueError,sqlite3.Error) as e:
        print(f"probe stopped: {e}",file=sys.stderr);raise SystemExit(2)
