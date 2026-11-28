"""Time the complete v2.1 development evaluation using fresh Codex CLI sessions."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
EVAL = HERE / "release/wiki-memory/eval"
DEFAULT_PYTHON = HERE.parent / "memory-experiment-20261119/venv/bin/python"
MODEL = "gpt-6-luna"

def now():
    return datetime.now(timezone.utc).isoformat()

def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    os.replace(tmp, path)

def run(args):
    dest = args.out.resolve()
    dest.mkdir(parents=True, exist_ok=False)
    python = str(args.host_python.absolute())
    env = os.environ.copy()
    env["WIKI_EVAL_LOCAL_TOKEN"] = secrets.token_urlsafe(32)
    usage=HERE/"budget.sqlite3"
    (dest/"usage.sqlite3").symlink_to(usage)
    command = [python,"-B",str(HERE/"governed_proxy.py"),"--ready",str(dest/"ready.json"),
               "--ledger",str(usage)]
    if args.calibration:
        command += ["--calibration",str(args.calibration.resolve())]
    config = dict(model_requested=MODEL, benchmark="v2.1/dev/all", harness="Codex CLI",
                  jobs=args.jobs, status="starting", start_utc=now())
    inputs = ["codex_adapter.py","codex_surface.py","codex_tools.py","release/wiki-memory/wiki.py","governed_proxy.py","budget.py","release/wiki-memory/eval/episodes/parallel.py",
              "release/wiki-memory/eval/episodes/run.py","release/wiki-memory/eval/run_eval.py"]
    config["file_sha256"] = {s:hashlib.sha256((HERE/s).read_bytes()).hexdigest() for s in inputs}
    config["cli_version"] = subprocess.run(["/opt/codex/bin/codex","--version"],capture_output=True,text=True,check=True).stdout.strip()
    save(dest/"timing.json",config)
    start = time.monotonic()
    proxy = subprocess.Popen(command,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        while not (dest/"ready.json").exists():
            if proxy.poll() is not None:
                raise RuntimeError(f"provider relay exited before ready: {proxy.returncode}")
            if time.monotonic()-start>40:
                raise RuntimeError("local relay failed to initialize")
            time.sleep(0.1)
        env["WIKI_EVAL_PROXY_URL"]=json.loads((dest/"ready.json").read_text())["url"]
        if not env["WIKI_EVAL_PROXY_URL"].startswith("http://127.0.0.1:"):
            raise ValueError("relay must use loopback")
        for name in ("OPENAI_API_KEY","OPENCODE_API_KEY"):
            env.pop(name,None)
        argv=[sys.executable,"-B",str(EVAL/"episodes/parallel.py"),"--scenario","all","--split","dev",
              "--arms","none","raw","wiki","--jobs",str(args.jobs),"--out",str(dest/"dev"),
              "--adapter-id",f"codex-cli/{MODEL}/v2.1","--adapter-json",json.dumps([python,"-B",str(HERE/"codex_adapter.py")]),
              "--pass-env","WIKI_EVAL_PROXY_URL","--pass-env","WIKI_EVAL_LOCAL_TOKEN"]
        config.update(status="running",evaluation_start_utc=now())
        save(dest/"timing.json",config)
        grade_start=time.monotonic()
        with (dest/"runner.stdout").open("w") as log:
            job=subprocess.run(argv,cwd=EVAL,env=env,stdout=log,stderr=subprocess.STDOUT)
        config["evaluation_seconds"]=round(time.monotonic()-grade_start,3)
        config.update(status="incomplete",returncode=job.returncode)
        summary=dest/"dev/summary.json"
        if summary.is_file():
            report=json.loads(summary.read_text())
            config["scores"]={arm:r["counts"] for arm,r in report["arms"].items()}
            config["primary"]={arm:r["counts"] for arm,r in report["primary"]["arms"].items()}
            if job.returncode==0 and report["all_arms_rankable"] and all(r["graded"]==13 for r in report["arms"].values()) and set(report["arms"])=={"none","raw","wiki"}:
                config["status"]="complete"
        return int(config["status"]!="complete")
    except Exception as e:
        config.update(status="incomplete",problem=str(e))
        return 1
    finally:
        config.update(end_utc=now(),elapsed_seconds=round(time.monotonic()-start,3))
        save(dest/"timing.json",config)
        proxy.terminate()
        try:
            proxy.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proxy.kill()
            proxy.wait()
        print(json.dumps({k:v for k,v in config.items() if k!="file_sha256"},ensure_ascii=False),flush=True)

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",required=True,type=Path)
    p.add_argument("--jobs",default=9,type=int)
    p.add_argument("--calibration",type=Path)
    p.add_argument("--host-python",type=Path,default=DEFAULT_PYTHON)
    raise SystemExit(run(p.parse_args()))
