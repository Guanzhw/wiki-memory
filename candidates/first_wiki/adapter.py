"""Use R03 everywhere; use a complete, equally bounded opening INDEX for short new projects."""

import argparse
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid

from first import opening

ROOT = Path(__file__).resolve().parent.parent
spec = spec_from_file_location("_first_handoff", ROOT / "selective_wiki/adapter.py")
shared = module_from_spec(spec)
spec.loader.exec_module(shared)
r03 = shared.adaptive
from source_wiki import save


def candidate(packet, cwd, evidence_dir, invoke):
    if (packet.get("arm"), packet.get("phase"), packet.get("index")) != ("wiki","solve","memory/INDEX.md"):
        return r03.candidate(packet,cwd,evidence_dir,invoke)
    memory, work = cwd/"memory", cwd/"work"
    offer = opening(memory, work)
    if offer is None:
        return r03.candidate(packet,cwd,evidence_dir,invoke)
    # The complete opening fits R01's full viewing budget. A shared-large R03 branch
    # therefore cannot exist with this history, so R03's native first INDEX is R01's.
    previous, _ = r03.r01.retrieval.render(memory,packet["prompt"],work)
    if not offer.missing_from(previous):
        return r03.candidate(packet,cwd,evidence_dir,invoke)
    if any(cwd.glob(".first-stage-*")) or (work/"answer.json").exists():
        raise RuntimeError("unresolved or submitted opening stage")
    spool = evidence_dir/".in-progress"/uuid.uuid4().hex
    spool.mkdir(parents=True)
    metadata = {"prior_index_sha256":shared.sha(previous.encode()),"sources":len(offer.sources)}
    view = offer.text.encode()

    def scoped(body,original,receipts):
        if (original/"memory/INDEX.md").read_bytes() != previous.encode():
            raise RuntimeError("incumbent opening changed")
        with tempfile.TemporaryDirectory(prefix=".first-stage-",dir=cwd) as temp:
            stage = Path(temp)
            shutil.copytree(original/"work",stage/"work")
            shutil.copytree(original/"memory",stage/"memory")
            if (stage/"work").stat().st_dev != work.stat().st_dev:
                raise RuntimeError("native artifact requires a same-filesystem handoff")
            # R03's ordinary branch changes only the root INDEX. Preserve its project
            # mirror, catalogue, originals and all other paths byte-for-byte.
            save(stage/"memory/INDEX.md",view)
            try:
                return invoke(body,stage,receipts)
            finally:
                shared.handoff(stage/"work",work,evidence_dir,spool,metadata)

    try:
        return r03.candidate(packet,cwd,spool,scoped)
    finally:
        for f in spool.glob("*.json"):
            proof = json.loads(f.read_bytes())
            if "publication_error" in metadata:
                proof["native_status"] = proof.get("status")
                proof["status"] = "error"
                proof["error_code"] = metadata["publication_error"]
            proof["first_wiki"] = metadata
            proof["evidence_wiki"].update(index_sha256=shared.sha(view), anchors=offer.anchors(),
                                          rendered_index=offer.text)
            save(evidence_dir/f.name,r03.r01.encoded(proof)+b"\n")
            f.unlink()
        if not any(spool.iterdir()):
            spool.rmdir()


def run(packet,cwd,evidence_dir):
    def invoke(body,root,spool):
        return r03.r01.baseline.run(body,root,os.environ["WIKI_EVAL_PROXY_URL"],
                                    os.environ["WIKI_EVAL_LOCAL_TOKEN"],evidence=spool)
    return candidate(packet,cwd,evidence_dir,invoke)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir","--evidence",type=Path,default=r03.r01.FAST/"stage-evidence")
    args=parser.parse_args()
    try:
        reply=run(json.load(sys.stdin),Path.cwd(),args.evidence_dir.resolve())
    except (ValueError,KeyError,OSError,RuntimeError,TypeError,subprocess.SubprocessError) as exc:
        print(json.dumps({"status":"error","error":type(exc).__name__}),file=sys.stderr)
        return 1
    print(json.dumps(reply),flush=True)
    return 0


if __name__=="__main__":
    raise SystemExit(main())
