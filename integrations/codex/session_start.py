"""Codex SessionStart handler, including its post-compaction source."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bridge import run_request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-dir", required=True, type=Path)
    project = parser.parse_args().project_dir
    event = json.load(sys.stdin)
    if event["hook_event_name"] != "SessionStart":
        raise ValueError("Expected a Codex SessionStart hook")
    session = f"codex:{event['session_id']}"
    # Codex supplies no task prompt at SessionStart. The hook can use the
    # public project history that already exists; a later tool call can refine it.
    view = run_request(project, {"op": "prepare", "session": session, "prompt": ""})
    context = (
        f"Project memory (wiki-memory). Snapshot for wiki_search, wiki_read, "
        f"and wiki_list: {session}\n\n{view['index']}"
    )
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "SessionStart", "additionalContext": context,
    }}))


if __name__ == "__main__":
    main()
