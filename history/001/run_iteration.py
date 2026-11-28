"""Execute one pre-registered wiki-memory research iteration with independent receipts."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import fcntl
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

HERE=Path(__file__).resolve().parent
FAST=HERE.parent/"wiki-eval-fast"
PREPAID_BASELINE=FAST/"codex-luna-dev-01"
PYTHON=HERE.parent/"memory-experiment-20261119/venv/bin/python"
CANDIDATE=HERE/"candidates/source_wiki/adapter.py"
BASE_ADAPTER=FAST/"codex_adapter.py"

def dump(path,data):
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data,indent=2,ensure_ascii=False)+"\n",encoding="utf8")
    tmp.replace(path)

def timestamp():
    return datetime.now(timezone.utc).isoformat()

def file_hashes():
    inputs=[HERE/"protocol.md",HERE/"study.py",Path(__file__).resolve(),
            FAST/"codex_adapter.py",FAST/"codex_tools.py",FAST/"governed_proxy.py",FAST/"budget.py",
            FAST/"release/wiki-memory/eval/episodes/parallel.py",FAST/"release/wiki-memory/eval/episodes/run.py",
            FAST/"release/wiki-memory/eval/run_eval.py",FAST/"release/wiki-memory/wiki.py"]
    inputs.extend(p for p in CANDIDATE.parent.iterdir() if p.suffix in (".py",".json") and not p.name.startswith("test"))
    return {str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(inputs)}

def wave(name, directory, adapter, split, arms, resume):
    target=directory/name
    cmd=[str(PYTHON),"-B",str(HERE/"study.py"),"--adapter",str(adapter),"--baseline",str(PREPAID_BASELINE),
         "--split",split,"--scenario","all","--arms",*arms,"--jobs",str(3*len(arms)),"--out",str(target)]
    if adapter==CANDIDATE:
        cmd += ["--adapter-arg=--evidence-dir", "--adapter-arg", str(target/"stage-evidence")]
    if target.exists():
        if not resume:
            raise ValueError("Existing wave: use --resume to verify it")
        cmd.append("--resume")
    with (directory/(name+".log")).open("a") as log:
        return subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT).returncode

def run(args):
    folder=args.out.resolve()
    folder.mkdir(parents=True,exist_ok=True)
    with (folder/"iteration.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        sourcehash=file_hashes()
        frozen=folder/"frozen.json"
        state_file=folder/"progress.json"
        if frozen.exists():
            if not args.resume or json.loads(frozen.read_text())["files"]!=sourcehash:
                raise ValueError("Existing study requires --resume and unchanged frozen contents")
        else:
            dump(frozen,{"frozen_utc":timestamp(),"files":sourcehash,"reference":str(PREPAID_BASELINE)})
        state={"phase":"development","updated_utc":timestamp()}
        dump(state_file,state)
        code=wave("dev-candidate",folder,CANDIDATE,"dev",["wiki"],args.resume)
        if code:
            state.update(phase="development_incomplete",exit=code,updated_utc=timestamp());dump(state_file,state)
            return 1
        if file_hashes()!=sourcehash:
            raise RuntimeError("Candidate or protocol changed after the development run")
        if args.dev_only:
            state.update(phase="development_complete",updated_utc=timestamp());dump(state_file,state)
            return 0
        state.update(phase="confirmation",updated_utc=timestamp());dump(state_file,state)
        with ThreadPoolExecutor(max_workers=2) as pool:
            b=pool.submit(wave,"confirmation-baseline",folder,BASE_ADAPTER,"confirmation",["wiki","raw"],args.resume)
            c=pool.submit(wave,"confirmation-candidate",folder,CANDIDATE,"confirmation",["wiki"],args.resume)
            codes=[b.result(),c.result()]
        if file_hashes()!=sourcehash:
            raise RuntimeError("Frozen study inputs changed")
        cmd=[str(PYTHON),"-B",str(HERE/"decide.py"),"--baseline-dev",str(PREPAID_BASELINE),
             "--candidate-dev",str(folder/"dev-candidate"),"--baseline-confirmation",str(folder/"confirmation-baseline"),
             "--candidate-confirmation",str(folder/"confirmation-candidate"),"--raw-confirmation",str(folder/"confirmation-baseline"),
             "--out",str(folder/"decision.json")]
        with (folder/"decision.log").open("a") as log:
            decision=subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT)
        state.update(phase="complete" if not any(codes) and decision.returncode==0 else "needs_review",
                     wave_exits=codes,decision_exit=decision.returncode,decision_code_sha256=hashlib.sha256((HERE/"decide.py").read_bytes()).hexdigest(),updated_utc=timestamp());dump(state_file,state)
        return int(state["phase"]!="complete")

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--resume",action="store_true")
    parser.add_argument("--dev-only",action="store_true")
    raise SystemExit(run(parser.parse_args()))
