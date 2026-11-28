"""A host-independent interface to the frozen r01 file archive and evidence view."""
import argparse
import base64
import builtins
import contextlib
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import shutil
import sqlite3
import sys
import tempfile
from uuid import uuid4

CANDIDATES = Path(__file__).resolve().parents[1] / "candidates"
PROJECT_INDEX = "10-Projects/evaluation/INDEX.md"
ARCHIVE_SHA = "b01fedc217f429d712057aaaef6ce32ae75e5465ef997ce96c822e76733aa48f"
RENDER_SHA = "650b423f8e0cb66da19b27c44fea37176b237b25334b817f081af4ed777294ac"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def load_frozen(relative, pin, archive=None):
    # evidence.py uses a top-level source_wiki import. Resolve it for this module only,
    # without changing the host's sys.path or replacing an unrelated source_wiki module.
    path = CANDIDATES / relative
    source = path.read_bytes()
    if sha(source) != pin:
        raise RuntimeError(f"Frozen r01 source does not match its pin: {relative}")
    name = "_wiki_memory_" + pin
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    if archive is not None:
        def resolve(target, globals=None, locals=None, fromlist=(), level=0):
            if target == "source_wiki" and level == 0:
                return archive
            return builtins.__import__(target, globals, locals, fromlist, level)
        module.__dict__["__builtins__"] = {**vars(builtins), "__import__": resolve}
    sys.modules[name] = module  # dataclasses resolves annotations through the defining module
    exec(compile(source, str(path), "exec"), module.__dict__)
    return module


_archive = load_frozen("source_wiki/source_wiki.py", ARCHIVE_SHA)
_evidence = load_frozen("evidence_wiki/evidence.py", RENDER_SHA, _archive)


def logical(name):
    ref = PurePosixPath(name)
    if not name or not ref.parts or ref.is_absolute() or PureWindowsPath(name).drive or ".." in ref.parts or "\\" in name or "\x00" in name:
        raise ValueError("Expected a project-relative logical file name")
    return ref


def clone_file(src, dest):
    # The archive publishes changed files with os.replace, so old snapshots stay immutable.
    try:
        return os.link(src, dest)
    except OSError:
        return shutil.copyfile(src, dest)


class WikiMemory:
    """A host binds one local root and a logical project. Sessions pin immutable views."""

    def __init__(self, store, project):
        if not isinstance(project, str) or not project:
            raise ValueError("A project key is required")
        self.root = Path(store).resolve() / "projects" / sha(project.encode("utf-8"))
        self.generations = self.root / "generations"
        self.generations.mkdir(parents=True, exist_ok=True)
        self.db = self.root / "sessions.sqlite3"
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS project (id INTEGER PRIMARY KEY, head TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS views (session TEXT PRIMARY KEY, generation TEXT NOT NULL, view TEXT NOT NULL)")
            if not db.execute("SELECT head FROM project WHERE id=1").fetchone():
                empty = self.generations / "empty"
                empty.mkdir(exist_ok=True)
                _archive.save(empty / "INDEX.md", b"# Project INDEX\n")
                db.execute("INSERT INTO project VALUES(1,'empty')")

    @contextlib.contextmanager
    def connection(self):
        with contextlib.closing(sqlite3.connect(self.db, timeout=30)) as db, db:
            yield db

    def _snapshot(self, session=None):
        with self.connection() as db:
            if session is None:
                name, = db.execute("SELECT head FROM project WHERE id=1").fetchone()
                return self.generations / name, None
            state = db.execute("SELECT generation,view FROM views WHERE session=?", (session,)).fetchone()
            if state is None:
                raise ValueError("Prepare this project session first")
            return self.generations / state[0], state[1]

    def ingest(self, source):
        """Archive one completed UTF-8 observation, preserving its exact input bytes."""
        if not isinstance(source, bytes):
            raise TypeError("ingest expects original UTF-8 bytes")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            head, = db.execute("SELECT head FROM project WHERE id=1").fetchone()
            with tempfile.TemporaryDirectory(prefix=".ingest-", dir=self.root) as tmp:
                pending = Path(tmp) / "memory"
                shutil.copytree(self.generations / head, pending, copy_function=clone_file)
                archived = _archive.Archive(pending, source, ("INDEX.md", PROJECT_INDEX))
                receipt = archived.receipt()
                if archived.created:
                    new_head = uuid4().hex
                    pending.rename(self.generations / new_head)
                    db.execute("UPDATE project SET head=? WHERE id=1", (new_head,))
                return receipt

    def prepare(self, session, prompt, public_inputs=None):
        """Pin a project snapshot and return the exact index and anchors for a fresh task."""
        if not isinstance(session, str) or not session or not isinstance(prompt, str):
            raise ValueError("A session key and task prompt are required")
        memory, _ = self._snapshot()
        with tempfile.TemporaryDirectory(prefix="wiki-public-") as tmp:
            work = Path(tmp)
            for name, value in (public_inputs or {}).items():
                rel = logical(name)
                if rel.as_posix() != name:
                    raise ValueError("Use canonical relative input names")
                path = work / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(value.encode("utf-8") if isinstance(value, str) else value)
            view, anchors = _evidence.render(memory, prompt, work)
        with self.connection() as db:
            db.execute("INSERT INTO views VALUES(?,?,?) ON CONFLICT(session) DO UPDATE SET "
                       "generation=excluded.generation,view=excluded.view", (session,memory.name,view))
        return {"index":view, "index_sha256":sha(view.encode("utf-8")), "anchors":anchors}

    def read(self, ref, session=None):
        memory, view = self._snapshot(session)
        is_link = ref.startswith("[[") and ref.endswith("]]")
        if is_link:
            ref = ref[2:-2].split("|",1)[0].split("#",1)[0]
        rel = logical(ref)
        if rel.parts[0] == "memory":
            rel = logical("/".join(rel.parts[1:]))
        path = memory / rel
        if is_link and path.suffix != ".md" and not path.is_file():
            path = Path(str(path) + ".md")
        if path == memory / "INDEX.md" and view is not None:
            return view
        if not path.is_file():
            raise ValueError("Unknown file reference")
        return path.read_text(encoding="utf-8")

    def list_files(self, session=None):
        memory, _ = self._snapshot(session)
        return [p.relative_to(memory).as_posix() for p in sorted(memory.rglob("*")) if p.is_file()]

    def search(self, query, session=None):
        memory, view = self._snapshot(session)
        folded = query.casefold()
        hits = []
        for path in sorted(memory.rglob("*")):
            if path.is_file():
                rel = path.relative_to(memory).as_posix()
                body = view if rel == "INDEX.md" and view is not None else path.read_text(encoding="utf-8")
                hits.extend([rel, n, line] for n,line in enumerate(body.splitlines(),1) if folded in line.casefold())
        return hits


def public_value(value):
    if isinstance(value, str):
        return value.encode("utf-8")
    if isinstance(value, dict) and set(value) == {"base64"}:
        return base64.b64decode(value["base64"], validate=True)
    raise ValueError("A public input must be UTF-8 text or an object containing base64")


def dispatch(project, req):
    op = req["op"]
    if op == "ingest":
        return project.ingest(public_value(req["source"]))
    if op == "prepare":
        files = {k:public_value(v) for k,v in req.get("public_inputs",{}).items()}
        return project.prepare(req["session"], req["prompt"], files)
    if op == "read":
        return project.read(req["ref"], req.get("session"))
    if op == "search":
        return project.search(req["query"], req.get("session"))
    if op == "list":
        return project.list_files(req.get("session"))
    raise ValueError("Unknown operation")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store",type=Path,required=True)
    parser.add_argument("--project",required=True)
    opts = parser.parse_args()
    project = WikiMemory(opts.store, opts.project)
    for line in sys.stdin:
        try:
            result = {"ok": True, "result": dispatch(project,json.loads(line))}
        except OSError as exc:
            result = {"ok": False, "error": exc.strerror or type(exc).__name__}
        except (KeyError,ValueError,TypeError,sqlite3.Error) as exc:
            result = {"ok": False, "error": str(exc)}
        print(json.dumps(result,ensure_ascii=False),flush=True)


if __name__=="__main__":
    main()
