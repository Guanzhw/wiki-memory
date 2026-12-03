"""Clock-triggered project maintenance. Run once from a scheduler, or keep a watcher running."""
import argparse
from contextlib import closing
import json
import math
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from integrations.bridge import bound_project, store_path
from plugin.wiki_notes import GARDENER_REF, open_project_memory

TASK = (f"Run the scheduled wiki-notes gardener for the current project. Read {GARDENER_REF} "
        "using wiki_read, then review current project notes for reusable cross-page decisions, "
        "duplication or inconsistencies. Check relevant evidence and exceptions. Apply useful changes "
        "with the wiki tools and read them back. If no changes are useful, finish.")


def content_version(memory):
    with memory.connection() as db:
        db.execute("BEGIN")
        head, = db.execute("SELECT head FROM project WHERE id=1").fetchone()
        objects = []
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='objects'").fetchone():
            objects = db.execute("SELECT id, revision FROM objects WHERE kind != 'index' OR revision > 1 ORDER BY id").fetchall()
    return json.dumps([head, objects]) if head != "empty" or objects else ""


def review(project, command):
    memory = open_project_memory(store_path(), bound_project(project), None)
    # Separate DB: serialize gardeners across worktrees without blocking normal note writes.
    with closing(sqlite3.connect(memory.db.with_name("gardener.sqlite3"), timeout=0)) as db, db:
        try:
            db.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as error:
            if str(error) == "database is locked":
                return "already running"
            raise
        db.execute("CREATE TABLE IF NOT EXISTS checkpoint (id INTEGER PRIMARY KEY, version TEXT NOT NULL)")
        version = content_version(memory)
        prior = db.execute("SELECT version FROM checkpoint WHERE id=1").fetchone()
        if not version or prior == (version,):
            return "unchanged"
        subprocess.run([*command, TASK], cwd=project, check=True)
        # Only acknowledge inputs seen at launch. Concurrent changes stay eligible on the next tick.
        db.execute("INSERT OR REPLACE INTO checkpoint VALUES(1,?)", (version,))
        return "review completed"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path.cwd())
    parser.add_argument("--host", required=True, choices=["pi", "codex", "opencode"])
    parser.add_argument("--executable", help="Path to the installed host CLI")
    parser.add_argument("--model", help="Use a specific model configured in this host")
    parser.add_argument("--every-minutes", type=float, help="Keep checking at this interval; otherwise check once")
    args = parser.parse_args()
    if args.every_minutes is not None and not (math.isfinite(args.every_minutes) and args.every_minutes > 0):
        parser.error("The interval must be positive and finite")
    argv = {"pi": ["--no-session", "-p"], "codex": ["exec", "--ephemeral", "--skip-git-repo-check"],
            "opencode": ["run"]}[args.host]
    cmd = [args.executable or args.host, *argv]
    if args.model:
        cmd += ["--model", args.model]
    project = args.project.resolve(strict=True)
    while True:
        try:
            print(review(project, cmd), flush=True)
        except (OSError, subprocess.CalledProcessError, sqlite3.Error) as error:
            if args.every_minutes is None:
                parser.exit(1, f"wiki-notes gardener: {error}\n")
            print(f"wiki-notes gardener: {error}", file=sys.stderr, flush=True)
        if args.every_minutes is None:
            break
        time.sleep(args.every_minutes * 60)


if __name__ == "__main__":
    main()
