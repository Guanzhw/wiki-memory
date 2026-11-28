"""Use the untouched R01 INDEX and replace only repeated prior input spans while reading."""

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

from refs import project

ROOT = Path(__file__).resolve().parent.parent
spec = spec_from_file_location("_ref_selective", ROOT / "selective_wiki/adapter.py")
shared = module_from_spec(spec)
spec.loader.exec_module(shared)
r01 = shared.r01
from source_wiki import save


@contextmanager
def audit(folder,memory,records):
    spool = folder/".in-progress"/uuid.uuid4().hex
    spool.mkdir(parents=True)
    before = shared.inventory(memory)
    meta = {"branch":"refs" if records else "r01","records":records,"persisted_before_sha256":before}
    try:
        yield spool, meta
    finally:
        after = shared.inventory(memory)
        meta["persisted_after_sha256"] = after
        for path in spool.glob("*.json"):
            proof = json.loads(path.read_bytes())
            if after != before or "publication_error" in meta:
                proof["native_status"] = proof.get("status")
                proof["status"] = "error"
                proof["error_code"] = meta.get("publication_error","PersistentMemoryChanged")
            proof["ref_wiki"] = meta
            save(folder/path.name,r01.encoded(proof)+b"\n")
            path.unlink()
        if not any(spool.iterdir()):
            spool.rmdir()
        if after != before:
            raise RuntimeError("persistent memory changed during solve")


def candidate(packet,cwd,evidence_dir,invoke):
    def ordinary(body,spool):
        return invoke(body,cwd,spool)
    if (packet.get("arm"),packet.get("phase"),packet.get("index")) != ("wiki","solve","memory/INDEX.md"):
        return r01.candidate(packet,cwd,evidence_dir,ordinary)
    memory,work = cwd/"memory",cwd/"work"
    if any(cwd.glob(".refs-stage-*")):
        raise RuntimeError("an interrupted stage requires inspection")
    files,records = project(memory,work)
    with audit(evidence_dir,memory,records) as (spool,meta):
        if not files:
            return r01.candidate(packet,cwd,spool,ordinary)

        def read_view(body,receipts):
            # R01 has just selected the evidence and injected its unmodified INDEX.
            if (work/"answer.json").exists():
                raise FileExistsError("this stage already has a submission")
            with tempfile.TemporaryDirectory(prefix=".refs-stage-",dir=cwd) as temp:
                shadow = Path(temp)
                shutil.copytree(memory,shadow/"memory")
                shutil.copytree(work,shadow/"work")
                if (shadow/"work").stat().st_dev != work.stat().st_dev:
                    raise RuntimeError("native artifact requires a same-filesystem handoff")
                for name,data in files.items():
                    target = shadow/"memory"/name
                    if name not in records and target.exists() and target.read_bytes() != data:
                        raise ValueError("a derived reference path collides with existing data")
                    save(target,data)
                try:
                    return invoke(body,shadow,receipts)
                finally:
                    shared.handoff(shadow/"work",work,evidence_dir,spool,meta)

        return r01.candidate(packet,cwd,spool,read_view)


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
    except (ValueError,KeyError,OSError,RuntimeError,TypeError,subprocess.SubprocessError) as exc:
        print(json.dumps({"status":"error", "error":type(exc).__name__}),file=sys.stderr)
        return 1
    print(json.dumps(reply),flush=True)
    return 0


if __name__=="__main__":
    raise SystemExit(main())
