"""Candidate stdio adapter for the frozen Codex CLI evaluator."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

from source_wiki import Archive, save

FAST = Path("/workspace/wiki-eval-fast")
sys.path.insert(0, str(FAST))
import codex_adapter as baseline
from codex_tools import PROJECT_INDEX

ZERO = dict.fromkeys(("input_tokens", "output_tokens", "tool_calls", "nonempty_memory_reads"), 0)
MAINTENANCE_NOTE = ("The original material is already archived and linked from the source catalog; "
                    "you can maintain topic pages without transcribing it.")


def packet_digest(packet):
    return hashlib.sha256(json.dumps(packet, ensure_ascii=False, sort_keys=True,
                                     allow_nan=False).encode()).hexdigest()


def write_json(path, doc):
    save(path, (json.dumps(doc, ensure_ascii=False, sort_keys=True) + "\n").encode())


def candidate(packet, cwd, evidence, invoke):
    """invoke(packet, evidence_dir) is the existing paid adapter; the local path never calls it."""
    if packet.get("arm") != "wiki" or packet.get("phase") != "ingest":
        return invoke(packet, evidence)
    if (packet.get("protocol") != "wiki-memory-eval/1" or packet.get("memory_dir") != "memory"
        or packet.get("work_dir") != "work" or packet.get("history_file") != "session.txt"):
        raise ValueError("invalid ingest packet")
    if not (cwd / "session.txt").is_file() or (cwd / "session.txt").is_symlink():
        raise ValueError("missing stage history")
    data = (cwd / "session.txt").read_bytes()
    started = time.time()
    archive = Archive(cwd / "memory", data, ("INDEX.md", PROJECT_INDEX))
    original = packet_digest(packet)
    evidence.mkdir(parents=True, exist_ok=True)
    if archive.kind == "own_submission":
        stage = uuid.uuid4().hex
        source = dict(archive.receipt(), original_packet_sha256=original)
        doc = {"stage":stage, "executor":"source_archive", "phase":"ingest", "arm":"wiki", "model":None,
               "started":started, "ended":time.time(), "exit":0, "status":"ok", "receipt_ids":[],
               "tools":[], "events":[], "index_injected":False, "packet_sha256":original,
               "history_sha256":archive.sha, "public_work_sha256":{}, "source_wiki":source,
               "metrics":dict(ZERO)}
        write_json(evidence / (stage+".json"), doc)
        return {"status":"ok", "metrics":dict(ZERO)}

    # Use a unique spool so concurrent observers can bind the real provider stage ID
    # to the exact archival transaction. Its original evidence survives an interrupted host.
    spool = evidence / ".in-progress" / uuid.uuid4().hex
    spool.mkdir(parents=True)
    effective = dict(packet, prompt=packet["prompt"]+" "+MAINTENANCE_NOTE)
    prior_to_writer = archive.receipt()
    ok = False
    try:
        reply = invoke(effective, spool)
        if len(list(spool.glob("*.json"))) != 1:
            raise ValueError("missing unique maintenance stage proof")
        archive.refresh()
        ok = True
        return reply
    finally:
        for file in spool.glob("*.json"):
            proof = json.loads(file.read_bytes())
            proof["executor"] = "codex_cli"
            info = archive.receipt() if ok else prior_to_writer
            proof["source_wiki"] = dict(info, original_packet_sha256=original, committed=ok)
            if not ok and proof.get("status") == "ok":
                proof["status"] = "error"
                proof["error_code"] = "post_ingest_not_committed"
            write_json(evidence / file.name, proof)
            file.unlink()
        if not any(spool.iterdir()):
            spool.rmdir()


def run(packet, cwd, evidence):
    def invoke(body, evidence_dir):
        return baseline.run(body, cwd, os.environ["WIKI_EVAL_PROXY_URL"],
                            os.environ["WIKI_EVAL_LOCAL_TOKEN"], evidence=evidence_dir)
    return candidate(packet, cwd, evidence, invoke)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir", "--evidence", type=Path, default=FAST/"stage-evidence")
    args=parser.parse_args()
    try:
        reply=run(json.load(sys.stdin), Path.cwd(), args.evidence_dir.resolve())
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(json.dumps({"status":"error","error":type(exc).__name__}),file=sys.stderr)
        return 1
    print(json.dumps(reply),flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
