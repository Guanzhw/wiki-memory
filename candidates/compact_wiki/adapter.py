"""Compact, source-linked project notes with the original Codex solve and delivery path."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid


HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/"source_wiki"))
sys.path.insert(0,str(HERE.parent/"evidence_wiki"))
from source_wiki import Archive, save
from compact import Book

FAST=Path("/workspace/wiki-eval-fast")
sys.path.insert(0,str(FAST))
import codex_adapter as baseline
from codex_tools import PROJECT_INDEX


ZERO=dict.fromkeys(("input_tokens","output_tokens","tool_calls","nonempty_memory_reads"),0)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encoded(obj):
    return json.dumps(obj,ensure_ascii=False,sort_keys=True,allow_nan=False).encode()


def candidate(packet,cwd,evidence_dir,invoke):
    if packet.get("arm")!="wiki":
        return invoke(packet,evidence_dir)
    if (packet.get("protocol")!="wiki-memory-eval/1" or packet.get("memory_dir")!="memory"
        or packet.get("work_dir")!="work" or packet.get("phase") not in ("ingest","solve")):
        raise ValueError("invalid stage packet")
    memory=cwd/"memory"
    evidence_dir.mkdir(exist_ok=True,parents=True)
    original=sha(encoded(packet))
    if packet["phase"]=="ingest":
        if packet.get("history_file")!="session.txt":
            raise ValueError("missing public history")
        raw=(cwd/"session.txt").read_bytes()
        started=time.time()
        archive=Archive(memory,raw,("INDEX.md",PROJECT_INDEX))
        stage=uuid.uuid4().hex
        book=Book(memory)
        book.write_pages(memory,("INDEX.md",PROJECT_INDEX))
        details=dict(archive.receipt(),original_packet_sha256=original)
        proof={"stage":stage,"phase":"ingest","arm":"wiki","executor":"source_archive","model":None,
               "started":started,"ended":time.time(),"status":"ok","exit":0,"receipt_ids":[],
               "tools":[],"events":[],"index_injected":False,"packet_sha256":original,
               "history_sha256":archive.sha,"public_work_sha256":{},"source_wiki":details,
               "metrics":dict(ZERO)}
        save(evidence_dir/(stage+".json"),encoded(proof)+b"\n")
        return {"status":"ok","metrics":dict(ZERO)}

    if packet.get("index")!="memory/INDEX.md":
        return invoke(packet,evidence_dir)
    index=memory/"INDEX.md"
    mirror=memory/PROJECT_INDEX
    old=index.read_bytes()
    prior_mirror=mirror.read_bytes() if mirror.is_file() else None
    text,anchors,coverage=Book(memory).render(memory,packet["prompt"],cwd/"work")
    view=text.encode()
    spool=evidence_dir/".in-progress"/uuid.uuid4().hex
    spool.mkdir(parents=True)
    try:
        save(index,view)
        if prior_mirror is not None:
            save(mirror,view)
        result=invoke(packet,spool)
        if len(list(spool.glob("*.json")))!=1:
            raise ValueError("missing unique solve receipt")
        return result
    finally:
        # The persisted project remains a source archive; each new task gets its own reading view.
        save(index,old)
        if prior_mirror is not None:
            save(mirror,prior_mirror)
        for file in spool.glob("*.json"):
            proof=json.loads(file.read_bytes())
            proof["evidence_wiki"]={"index_sha256":sha(view),"archive_index_sha256":sha(old),
                                    "anchors":anchors,"rendered_index":text}
            proof["compact_wiki"]={"coverage":coverage}
            save(evidence_dir/file.name,encoded(proof)+b"\n")
            file.unlink()
        if not any(spool.iterdir()):
            spool.rmdir()


def run(packet,cwd,evidence_dir):
    def invoke(body,where):
        return baseline.run(body,cwd,os.environ["WIKI_EVAL_PROXY_URL"],
                            os.environ["WIKI_EVAL_LOCAL_TOKEN"],evidence=where)
    return candidate(packet,cwd,evidence_dir,invoke)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir","--evidence",type=Path,default=FAST/"stage-evidence")
    args=parser.parse_args()
    try:
        print(json.dumps(run(json.load(sys.stdin),Path.cwd(),args.evidence_dir.resolve())),flush=True)
    except (ValueError,KeyError,OSError,RuntimeError,TypeError,subprocess.SubprocessError) as exc:
        print(json.dumps({"status":"error","error":type(exc).__name__}),file=sys.stderr)
        return 1
    return 0


if __name__=="__main__":
    raise SystemExit(main())
