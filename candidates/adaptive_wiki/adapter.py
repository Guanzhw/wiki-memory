"""R01 on ordinary history; source-bound compact overlay for demonstrably repeated large inputs."""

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

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE.parent/n) for n in ("evidence_wiki","compact_wiki","source_wiki")]
spec=spec_from_file_location("_adaptive_frozen_r01",HERE.parent/"evidence_wiki/adapter.py")
r01=module_from_spec(spec)
spec.loader.exec_module(r01)
from adaptive import Book, bind, inventory, render, reused, sha
from source_wiki import save


@contextmanager
def receipt_scope(directory,info):
    spool=directory/".in-progress"/uuid.uuid4().hex
    spool.mkdir(parents=True)
    try:
        yield spool
    finally:
        for path in spool.glob("*.json"):
            proof=json.loads(path.read_bytes())
            if "publication_error" in info:
                proof["native_status"]=proof.get("status")
                proof["status"]="error"
                proof["error_code"]=info["publication_error"]
            proof["adaptive_wiki"]=info
            save(directory/path.name,r01.encoded(proof)+b"\n")
            path.unlink()
        if not any(spool.iterdir()):
            spool.rmdir()


def publish(work,original):
    """Make the actual MCP submission visible using the same inode on the same filesystem."""
    answer=work/"answer.json"
    if answer.is_file() and not answer.is_symlink():
        os.link(answer,original/"answer.json")
        return sha(answer.read_bytes())
    return None


def candidate(packet,cwd,evidence_dir,invoke):
    # invoke accepts the real stage root explicitly; only the scoped overlay path changes it.
    def ordinary(body,where):
        return invoke(body,cwd,where)
    if packet.get("arm")!="wiki" or packet.get("phase")!="solve" or packet.get("index")!="memory/INDEX.md":
        return r01.candidate(packet,cwd,evidence_dir,ordinary)
    memory,work=cwd/"memory",cwd/"work"
    if any(cwd.glob(".adaptive-stage-*")):
        raise RuntimeError("an interrupted adaptive stage requires inspection")
    book=Book(memory)
    hits=reused(book,work)
    before=inventory(memory)
    info={"branch":"shared_large_attachment" if hits else "r01","threshold_characters":r01.retrieval.VIEW_CHARACTERS,
          "matched":hits,"persisted_before_sha256":before}
    with receipt_scope(evidence_dir,info) as spool:
        try:
            if not hits:
                # Identical incumbent stage root, packet, index renderer and tool surface.
                return r01.candidate(packet,cwd,spool,ordinary)
            if (work/"answer.json").exists():
                raise FileExistsError("stage already has a submitted artifact")
            # Place the staging directory inside work's parent filesystem. The work copy is
            # made before the temporary environment is populated. Only native ANSWER can deliver.
            with tempfile.TemporaryDirectory(prefix=".adaptive-stage-",dir=cwd) as tmp:
                shadow=Path(tmp)
                shutil.copytree(memory,shadow/"memory")
                shutil.copytree(work,shadow/"work")
                if (shadow/"work").stat().st_dev!=work.stat().st_dev:
                    raise RuntimeError("stage and handoff must share a filesystem")
                overlay=shadow/"memory"
                bind(book,overlay,("INDEX.md",r01.PROJECT_INDEX),hits)
                text,anchors,coverage=render(book,overlay,packet["prompt"],shadow/"work")
                view=text.encode()
                save(overlay/"INDEX.md",view)
                save(overlay/r01.PROJECT_INDEX,view)
                info.update(index_sha256=sha(view),coverage=coverage,anchors=anchors)
                try:
                    out=invoke(packet,shadow,spool)
                    if len(list(spool.glob("*.json")))!=1:
                        raise ValueError("missing unique native solve proof")
                    return out
                finally:
                    try:
                        info["delivered_sha256"]=publish(shadow/"work",work)
                    except OSError as exc:
                        info["publication_error"]=type(exc).__name__
                        artifact=shadow/"work/answer.json"
                        if artifact.is_file():
                            # Keep the original bytes outside the disposable reader even if
                            # someone else has already committed to the destination.
                            recovery=spool/"unpublished-answer.artifact"
                            with recovery.open("xb") as out:
                                out.write(artifact.read_bytes())
                            info["pending_artifact"]=str(recovery.relative_to(evidence_dir))
                            info["pending_sha256"]=sha(recovery.read_bytes())
                        raise
                    for p in spool.glob("*.json"):
                        proof=json.loads(p.read_bytes())
                        proof["evidence_wiki"]={"index_sha256":sha(view),"archive_index_sha256":sha((memory/"INDEX.md").read_bytes()),
                                                "anchors":anchors,"rendered_index":text}
                        save(p,r01.encoded(proof)+b"\n")
        finally:
            info["persisted_after_sha256"]=inventory(memory)
            if info["persisted_after_sha256"]!=before:
                raise RuntimeError("persistent Wiki tree differs after solve")


def run(packet,cwd,evidence_dir):
    def invoke(body,root,where):
        return r01.baseline.run(body,root,os.environ["WIKI_EVAL_PROXY_URL"],
                                 os.environ["WIKI_EVAL_LOCAL_TOKEN"],evidence=where)
    return candidate(packet,cwd,evidence_dir,invoke)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir","--evidence",type=Path,default=r01.FAST/"stage-evidence")
    args=parser.parse_args()
    try:
        print(json.dumps(run(json.load(sys.stdin),Path.cwd(),args.evidence_dir.resolve())),flush=True)
    except (OSError,ValueError,KeyError,RuntimeError,TypeError,subprocess.SubprocessError) as exc:
        print(json.dumps({"status":"error","error":type(exc).__name__}),file=sys.stderr)
        return 1
    return 0


if __name__=="__main__":
    raise SystemExit(main())
