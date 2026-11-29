"""A host-independent interface to frozen local wiki-memory engines."""
import argparse
import base64
import builtins
import contextlib
from functools import lru_cache
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import shutil
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
from uuid import uuid4

CANDIDATES = Path(__file__).resolve().parents[1] / "candidates"
PROJECT_INDEX = "10-Projects/evaluation/INDEX.md"
ARCHIVE_SHA = "b01fedc217f429d712057aaaef6ce32ae75e5465ef997ce96c822e76733aa48f"
RENDER_SHA = "650b423f8e0cb66da19b27c44fea37176b237b25334b817f081af4ed777294ac"
COMPACT_SHA = "e57c89acbaaddd0545e4927e1eeb6f8616dac6a95bd1a792f458d9aeaa7baad5"
ADAPTIVE_SHA = "a8a806202d448f29516602ee01452ada8e5305ecfc73757a2a4b71e8f3318b1e"
RECORD_SHA = "bce393d3fc31e1e1726603772f7b2ad6d214bd022a36bd0a99eeabb04a4bce45"
REF_SHA = "a15d5289b725cff763293d9e538482148159cc1645a7689cbdeedf0be5c9bf1e"
FIRST_SHA = "07a8fa342a6182de50693cd48a27bac2b981d60e09d3f2b52c21c72a7a5a2001"
DEFAULT_ENGINE = "r07"
ENGINES = ("r01", "r02", "r03", "r04", "r05", "r06", "r07")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def _save_bytes(path, data):
    if path.is_file() and path.read_bytes() == data:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    staged = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with staged:
            staged.write(data)
        # Windows requires the temporary handle to be closed before replacement.
        os.replace(staged.name, path)
    finally:
        Path(staged.name).unlink(missing_ok=True)


def _archive_directory(directory):
    # Digest-based filenames can exceed MAX_PATH even in a short user profile.
    # Extended paths apply only to native filesystem I/O; references stay logical.
    if isinstance(directory, PureWindowsPath):
        name = str(directory)
        if name.startswith(("\\\\?\\", "\\\\.\\")):
            return directory
        if name.startswith("\\\\"):
            return type(directory)("\\\\?\\UNC\\" + name[2:])
        return type(directory)("\\\\?\\" + name)
    return directory


def load_frozen(relative, pin, **dependencies):
    # Resolve the candidate's top-level imports privately, without changing host modules.
    path = CANDIDATES / relative
    source = path.read_bytes()
    if sha(source) != pin:
        raise RuntimeError(f"Frozen engine source does not match its pin: {relative}")
    name = "_wiki_memory_" + pin
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    if dependencies:
        def resolve(target, globals=None, locals=None, fromlist=(), level=0):
            if level == 0 and target in dependencies:
                return dependencies[target]
            return builtins.__import__(target, globals, locals, fromlist, level)
        module.__dict__["__builtins__"] = {**vars(builtins), "__import__": resolve}
    sys.modules[name] = module  # dataclasses resolves annotations through the defining module
    exec(compile(source, str(path), "exec"), module.__dict__)
    return module


_archive = load_frozen("source_wiki/source_wiki.py", ARCHIVE_SHA)
# Keep the frozen archive format and plug in the host's atomic file writer.
_archive.save = _save_bytes
_evidence = load_frozen("evidence_wiki/evidence.py", RENDER_SHA, source_wiki=_archive)


@lru_cache(maxsize=1)
def compact_engine():
    return load_frozen("compact_wiki/compact.py", COMPACT_SHA, source_wiki=_archive, evidence=_evidence)


@lru_cache(maxsize=1)
def adaptive_engine():
    return load_frozen("adaptive_wiki/adaptive.py", ADAPTIVE_SHA, compact=compact_engine(),
                       source_wiki=_archive, evidence=_evidence)


@lru_cache(maxsize=1)
def record_engine():
    # The frozen script prepends its sibling imports to sys.path. Keep that list local
    # to the script; load_frozen already supplies the exact two dependencies.
    return load_frozen("record_wiki/records.py", RECORD_SHA, source_wiki=_archive,
                       evidence=_evidence, sys=SimpleNamespace(path=[]))


@lru_cache(maxsize=1)
def ref_engine():
    return load_frozen("ref_wiki/refs.py", REF_SHA, source_wiki=_archive,
                       evidence=_evidence, sys=SimpleNamespace(path=[]))


@lru_cache(maxsize=1)
def first_engine():
    return load_frozen("first_wiki/first.py", FIRST_SHA, source_wiki=_archive,
                       evidence=_evidence, sys=SimpleNamespace(path=[]))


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

    def __init__(self, store, project, *, engine=None):
        if not isinstance(project, str) or not project:
            raise ValueError("A project key is required")
        root = Path(store).resolve()
        project_dir = Path("projects") / sha(project.encode("utf-8"))
        if engine is None:
            legacy_db = root / project_dir / "sessions.sqlite3"
            default_db = root / "engines" / DEFAULT_ENGINE / project_dir / "sessions.sqlite3"
            engine = "r01" if legacy_db.is_file() and not default_db.is_file() else DEFAULT_ENGINE
        if engine not in ENGINES:
            raise ValueError("Unknown wiki-memory engine")
        self._engine = engine
        self._compact = compact_engine() if engine == "r02" else None
        self._adaptive = adaptive_engine() if engine in ("r03","r04","r07") else None
        self._records = record_engine() if engine == "r05" else None
        self._refs = ref_engine() if engine == "r06" else None
        self._first = first_engine() if engine == "r07" else None
        if engine != "r01":
            root = root / "engines" / engine
        project_directory = root / project_dir
        self.db = project_directory / "sessions.sqlite3"
        self.root = _archive_directory(project_directory)
        self.generations = self.root / "generations"
        self.generations.mkdir(parents=True, exist_ok=True)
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
                if self._compact is not None:
                    self._compact.Book(pending).write_pages(pending, ("INDEX.md", PROJECT_INDEX))
                receipt = archived.receipt()
                if archived.created:
                    new_head = uuid4().hex
                    pending.rename(self.generations / new_head)
                    db.execute("UPDATE project SET head=? WHERE id=1", (new_head,))
                return receipt

    def _session_tree(self, memory, files):
        with tempfile.TemporaryDirectory(prefix=".reading-", dir=self.root) as directory:
            shadow = Path(directory) / "memory"
            shutil.copytree(memory, shadow, copy_function=clone_file)
            for name, body in files.items():
                _archive.save(shadow / name, body)
            generation = "view-" + uuid4().hex
            shadow.rename(self.generations / generation)
        return generation

    def _reading_view(self, memory, prompt, work):
        if self._refs is not None:
            files, records = self._refs.project(memory, work)
            # R01 ranks the persistent originals before the reader sees substitutions.
            view, anchors = _evidence.render(memory, prompt, work)
            if not files:
                return memory.name, view, anchors, {"branch":"r01", "records":records}
            for name, body in files.items():
                path = memory / name
                if name not in records and path.exists() and path.read_bytes() != body:
                    raise ValueError("a derived reference path collides with existing data")
            # Only the root index is injected on the frozen R01 path.
            files["INDEX.md"] = view.encode("utf-8")
            generation = self._session_tree(memory, files)
            return generation, view, anchors, {"branch":"refs", "records":records}
        if self._records is not None:
            view, pages, anchors, coverage = self._records.render(memory, prompt, work)
            for name in ("INDEX.md", PROJECT_INDEX):
                pages[name] = view.encode("utf-8")
            generation = self._session_tree(memory, pages)
            return generation, view, anchors, {"coverage":coverage}
        if self._adaptive is not None:
            book = self._adaptive.Book(memory)
            matched = self._adaptive.reused(book, work)
            if matched:
                # Only this session sees the temporary catalog, reading pages, attachments
                # and both INDEX files. Never publish the reading tree as the project's head.
                with tempfile.TemporaryDirectory(prefix=".reading-",dir=self.root) as directory:
                    shadow = Path(directory) / "memory"
                    shutil.copytree(memory, shadow, copy_function=clone_file)
                    if self._engine == "r04":
                        # Match the selective adapter's R02 staging and fresh-book read.
                        book.write_pages(shadow, ("INDEX.md", PROJECT_INDEX))
                        view, anchors, coverage = self._adaptive.Book(shadow).render(shadow, prompt, work)
                        branch = "r02"
                    else:
                        self._adaptive.bind(book, shadow, ("INDEX.md", PROJECT_INDEX), matched)
                        view, anchors, coverage = self._adaptive.render(book, shadow, prompt, work)
                        branch = "shared_large_attachment"
                    for key in ("INDEX.md", PROJECT_INDEX):
                        _archive.save(shadow / key, view.encode("utf-8"))
                    generation = "view-" + uuid4().hex
                    shadow.rename(self.generations / generation)
                return generation, view, anchors, {"branch":branch, "matched":matched, "coverage":coverage}
            view, anchors = _evidence.render(memory,prompt,work)
            extra = {"branch":"r01","matched":matched}
            if self._first is not None:
                opening = self._first.project(memory, work, view)
                if opening is not None:
                    previous = view
                    view, anchors = opening
                    extra["first_wiki"] = {"prior_index_sha256":sha(previous.encode("utf-8")),
                                           "sources":len(anchors)}
            return memory.name, view, anchors, extra
        if self._compact is not None:
            view, anchors, coverage = self._compact.Book(memory).render(memory,prompt,work)
            return memory.name, view, anchors, {"coverage":coverage}
        view, anchors = _evidence.render(memory,prompt,work)
        return memory.name, view, anchors, {}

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
            generation, view, anchors, extra = self._reading_view(memory, prompt, work)
        # The frozen host first wrote the rendered bytes, then read them with universal
        # newlines for both prompt injection and file tools. R02 can inline raw CRLF.
        visible = view.replace("\r\n", "\n").replace("\r", "\n")
        if visible != view:
            extra["rendered_index_sha256"] = sha(view.encode("utf-8"))
        with self.connection() as db:
            db.execute("INSERT INTO views VALUES(?,?,?) ON CONFLICT(session) DO UPDATE SET "
                       "generation=excluded.generation,view=excluded.view", (session,generation,visible))
        return {"index":visible, "index_sha256":sha(visible.encode("utf-8")), "anchors":anchors, **extra}

    def _visible_body(self, memory, path, view):
        rel = path.relative_to(memory).as_posix()
        if view is not None and (rel == "INDEX.md" or self._compact is not None and rel == PROJECT_INDEX):
            return view
        return path.read_text(encoding="utf-8")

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
        if not path.is_file():
            raise ValueError("Unknown file reference")
        return self._visible_body(memory,path,view)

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
                body = self._visible_body(memory,path,view)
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
    parser.add_argument("--engine",choices=ENGINES,
                        help="Defaults to r07 for new projects and preserves existing r01-only projects")
    opts = parser.parse_args()
    project = WikiMemory(opts.store, opts.project, engine=opts.engine)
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
