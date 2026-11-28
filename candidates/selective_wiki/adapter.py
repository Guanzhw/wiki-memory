"""Select the original evidence or compact reading experience for this session."""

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


CANDIDATES = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CANDIDATES / "adaptive_wiki"))


def frozen_adapter(directory):
    spec = spec_from_file_location("_selective_" + directory, CANDIDATES / directory / "adapter.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


adaptive = frozen_adapter("adaptive_wiki")
r01 = adaptive.r01
r02 = frozen_adapter("compact_wiki")
from adaptive import inventory, reused, sha
from source_wiki import save


@contextmanager
def audit(folder, memory, branch, matches):
    spool = folder / ".in-progress" / uuid.uuid4().hex
    spool.mkdir(parents=True)
    old_hash = inventory(memory)
    metadata = {"branch": branch, "matched": matches, "persisted_before_sha256": old_hash}
    try:
        yield spool, metadata
    finally:
        metadata["persisted_after_sha256"] = inventory(memory)
        changed = metadata["persisted_after_sha256"] != old_hash
        for file in spool.glob("*.json"):
            proof = json.loads(file.read_bytes())
            if changed or "publication_error" in metadata:
                proof["native_status"] = proof.get("status")
                proof["status"] = "error"
                proof["error_code"] = metadata.get("publication_error", "PersistentMemoryChanged")
            proof["selective_wiki"] = metadata
            save(folder / file.name, r01.encoded(proof) + b"\n")
            file.unlink()
        if not any(spool.iterdir()):
            spool.rmdir()
        if changed:
            raise RuntimeError("persistent wiki content changed during reading")


def handoff(shadow_work, work, audit_dir, spool, metadata):
    try:
        metadata["delivered_sha256"] = adaptive.publish(shadow_work, work)
    except OSError as exc:
        metadata["publication_error"] = type(exc).__name__
        source = shadow_work / "answer.json"
        if source.is_file():
            recovery = spool / "unpublished-answer.artifact"
            with recovery.open("xb") as stream:
                stream.write(source.read_bytes())
            metadata["pending_artifact"] = str(recovery.relative_to(audit_dir))
            metadata["pending_sha256"] = sha(recovery.read_bytes())
        raise


def candidate(packet, cwd, evidence_dir, invoke):
    def ordinary(body, spool):
        return invoke(body, cwd, spool)

    if (packet.get("arm"), packet.get("phase"), packet.get("index")) != ("wiki", "solve", "memory/INDEX.md"):
        return r01.candidate(packet, cwd, evidence_dir, ordinary)

    if any(cwd.glob(".selective-stage-*")):
        raise RuntimeError("an interrupted stage requires inspection")
    work, memory = cwd / "work", cwd / "memory"
    book = r02.Book(memory)
    matches = reused(book, work)
    branch = "r02" if matches else "r01"
    with audit(evidence_dir, memory, branch, matches) as (spool, metadata):
        if not matches:
            return r01.candidate(packet, cwd, spool, ordinary)
        if (work / "answer.json").exists():
            raise FileExistsError("stage already has a submitted artifact")
        with tempfile.TemporaryDirectory(prefix=".selective-stage-", dir=cwd) as tmp:
            shadow = Path(tmp)
            shutil.copytree(memory, shadow / "memory")
            shutil.copytree(work, shadow / "work")
            if (shadow / "work").stat().st_dev != work.stat().st_dev:
                raise RuntimeError("native artifact requires a same-filesystem handoff")
            # This is the exact compact materialization used after R02's local ingest.
            book.write_pages(shadow / "memory", ("INDEX.md", r02.PROJECT_INDEX))
            try:
                return r02.candidate(packet, shadow, spool, lambda body, receipts: invoke(body, shadow, receipts))
            finally:
                handoff(shadow / "work", work, evidence_dir, spool, metadata)


def run(packet, cwd, evidence_dir):
    def invoke(body, root, receipts):
        return r01.baseline.run(body, root, os.environ["WIKI_EVAL_PROXY_URL"],
                                os.environ["WIKI_EVAL_LOCAL_TOKEN"], evidence=receipts)

    return candidate(packet, cwd, evidence_dir, invoke)


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--evidence-dir", "--evidence", type=Path, default=r01.FAST / "stage-evidence")
    evidence_dir = args.parse_args().evidence_dir.resolve()
    try:
        reply = run(json.load(sys.stdin), Path.cwd(), evidence_dir)
    except (OSError, ValueError, KeyError, RuntimeError, TypeError, subprocess.SubprocessError) as exc:
        print(json.dumps({"status":"error", "error":type(exc).__name__}), file=sys.stderr)
        return 1
    print(json.dumps(reply), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
