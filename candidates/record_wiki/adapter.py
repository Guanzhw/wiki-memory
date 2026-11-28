"""Run source-bound reading on the frozen native Codex solve path."""

import argparse
from contextlib import contextmanager
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid

from records import render

HERE = Path(__file__).resolve().parent
spec = spec_from_file_location("_record_selective", HERE.parent / "selective_wiki/adapter.py")
shared = module_from_spec(spec)
spec.loader.exec_module(shared)
r01 = shared.r01
from source_wiki import save


@contextmanager
def audit(folder, memory, proof_fields):
    spool = folder / ".in-progress" / uuid.uuid4().hex
    spool.mkdir(parents=True)
    before = shared.inventory(memory)
    info = {"persisted_before_sha256":before}
    try:
        yield spool, info
    finally:
        after = shared.inventory(memory)
        info["persisted_after_sha256"] = after
        for f in spool.glob("*.json"):
            proof = json.loads(f.read_bytes())
            if before != after or "publication_error" in info:
                proof["native_status"] = proof.get("status")
                proof["status"] = "error"
                proof["error_code"] = info.get("publication_error","PersistentMemoryChanged")
            proof.update(proof_fields)
            proof["record_wiki"] = info
            save(folder / f.name, r01.encoded(proof) + b"\n")
            f.unlink()
        if not any(spool.iterdir()):
            spool.rmdir()
        if before != after:
            raise RuntimeError("persistent wiki content changed during reading")


def candidate(packet, cwd, evidence_dir, invoke):
    def normal(body, receipts):
        return invoke(body, cwd, receipts)
    if (packet.get("arm"),packet.get("phase"),packet.get("index")) != ("wiki","solve","memory/INDEX.md"):
        return r01.candidate(packet,cwd,evidence_dir,normal)
    if any(cwd.glob(".record-stage-*")):
        raise RuntimeError("an interrupted stage requires inspection")
    work, memory = cwd/"work", cwd/"memory"
    if (work/"answer.json").exists():
        raise FileExistsError("this stage already has a submission")
    text, pages, anchors, coverage = render(memory,packet["prompt"],work)
    view = text.encode()
    proof_fields = {"evidence_wiki":{"index_sha256":shared.sha(view), "rendered_index":text, "anchors":anchors,
                                     "archive_index_sha256":shared.sha((memory/"INDEX.md").read_bytes())}}
    with audit(evidence_dir,memory,proof_fields) as (spool, info):
        info.update(coverage=coverage, page_sha256={name:shared.sha(data) for name,data in pages.items()})
        with tempfile.TemporaryDirectory(prefix=".record-stage-",dir=cwd) as tmp:
            shadow = Path(tmp)
            shutil.copytree(work,shadow/"work")
            shutil.copytree(memory,shadow/"memory")
            if (shadow/"work").stat().st_dev != work.stat().st_dev:
                raise RuntimeError("native artifact requires a same-filesystem handoff")
            for name, data in pages.items():
                save(shadow/"memory"/name,data)
            for name in ("INDEX.md",r01.PROJECT_INDEX):
                save(shadow/"memory"/name,view)
            try:
                output = invoke(packet,shadow,spool)
                if len(list(spool.glob("*.json"))) != 1:
                    raise ValueError("missing unique native stage receipt")
                return output
            finally:
                shared.handoff(shadow/"work",work,evidence_dir,spool,info)


def run(packet,cwd,evidence_dir):
    def invoke(body,root,spool):
        return r01.baseline.run(body,root,os.environ["WIKI_EVAL_PROXY_URL"],
                                os.environ["WIKI_EVAL_LOCAL_TOKEN"],evidence=spool)
    return candidate(packet,cwd,evidence_dir,invoke)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir","--evidence",type=Path,default=r01.FAST/"stage-evidence")
    args=parser.parse_args()
    try:
        reply=run(json.load(sys.stdin),Path.cwd(),args.evidence_dir.resolve())
    except (OSError,ValueError,KeyError,RuntimeError,TypeError,subprocess.SubprocessError) as exc:
        print(json.dumps({"status":"error","error":type(exc).__name__}),file=sys.stderr)
        return 1
    print(json.dumps(reply),flush=True)
    return 0


if __name__=="__main__":
    raise SystemExit(main())
