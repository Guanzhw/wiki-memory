"""Install the wiki-notes server and lifecycle hook for one Codex project."""
import argparse
import base64
import json
import os
from pathlib import Path
import shlex
import stat
import sys
import tempfile
import tomllib

BEGIN = "# >>> wiki-notes for Codex >>>"
BEGIN_JOINED = BEGIN + " (preceding newline added by installer)"
END = "# <<< wiki-notes for Codex <<<"
OLD_BEGIN = "# >>> wiki-memory for Codex >>>"
OLD_JOINED = OLD_BEGIN + " (preceding newline added by installer)"
OLD_END = "# <<< wiki-memory for Codex <<<"
HERE = Path(__file__).resolve().parent


def hook_command(argv):
    if os.name != "nt":
        return shlex.join(argv)
    # Codex on Windows can run a hook through CMD or PowerShell. Start the
    # same PowerShell command in both, keeping paths as literal arguments.
    arguments = " ".join("'" + arg.replace("'", "''") + "'" for arg in argv)
    script = "& " + arguments + "; exit $LASTEXITCODE"
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    return "powershell.exe -NoProfile -NonInteractive -EncodedCommand " + encoded


def config_block(project, begin=BEGIN):
    interpreter = sys.executable
    bridge = str(HERE.parent / "bridge.py")
    args = ["-X", "utf8", "-B", bridge, "mcp", "--image-only-media", "--project-dir", str(project)]
    hook = hook_command([interpreter, "-X", "utf8", "-B",
                         str(HERE / "session_start.py"), "--project-dir", str(project)])
    # JSON strings and these string arrays are valid TOML.
    def quote(value):
        return json.dumps(value, ensure_ascii=False)
    return "\n".join((
        begin,
        "[mcp_servers.wiki_notes]",
        "command = " + quote(interpreter),
        "args = " + quote(args),
        'env_vars = ["WIKI_NOTES_STORE", "WIKI_NOTES_PROJECT", "WIKI_MEMORY_STORE", "WIKI_MEMORY_PROJECT", "XDG_DATA_HOME", "LOCALAPPDATA"]',
        "",
        "[[hooks.SessionStart]]",
        'matcher = "^(startup|resume|clear|compact|fork)$"',
        "[[hooks.SessionStart.hooks]]",
        'type = "command"',
        "command = " + quote(hook),
        'statusMessage = "Reading project notes"',
        "additionalContextLimit = 0",
        *[line for event in ("UserPromptSubmit", "PostToolUse") for line in (
            "", "[[hooks." + event + "]]", "[[hooks." + event + ".hooks]]",
            'type = "command"', "command = " + quote(hook),
            'statusMessage = "Checking project note changes"', "additionalContextLimit = 0")],
        END,
        "",
    ))


def update(project, remove=False):
    if not project.is_dir():
        raise ValueError(f"Project directory does not exist: {project}")
    path = project / ".codex" / "config.toml"
    previous = path.read_bytes() if path.exists() else b""
    # Codex accepts a BOM from Windows editors. Keep it on updates and removal.
    bom = b"\xef\xbb\xbf" if previous.startswith(b"\xef\xbb\xbf") else b""
    text = previous[len(bom):].decode("utf-8")
    lines = text.splitlines(keepends=True)
    starts = [i for i,line in enumerate(lines) if line.rstrip("\r\n") in (BEGIN, BEGIN_JOINED, OLD_BEGIN, OLD_JOINED)]
    ends = [i for i,line in enumerate(lines) if line.rstrip("\r\n") in (END, OLD_END)]
    if starts or ends:
        if len(starts) != 1 or len(ends) != 1 or starts[0] >= ends[0]:
            raise ValueError(f"Cannot identify the existing wiki-notes block in {path}")
        before = "".join(lines[:starts[0]])
        after = "".join(lines[ends[0] + 1:])
        if not after and lines[starts[0]].rstrip("\r\n") in (BEGIN_JOINED, OLD_JOINED):
            before = before.removesuffix("\n").removesuffix("\r")
        original = before + after
    else:
        original = text
    if remove:
        updated = original
    else:
        if "wiki_notes" in tomllib.loads(original).get("mcp_servers", {}):
            raise ValueError(f"An existing wiki_notes MCP server in {path} needs review")
        separator = "\r\n" if "\r\n" in text else "\n"
        begin = BEGIN
        if original and not original.endswith("\n"):
            original += separator
            begin = BEGIN_JOINED
        updated = original + config_block(project, begin).replace("\n", separator)
    tomllib.loads(updated)
    data = bom + updated.encode("utf-8")
    if data == previous:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        stream.write(data)
    try:
        if path.exists():
            tmp.chmod(stat.S_IMODE(path.stat().st_mode))
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path.cwd(),
                        help="Target project root (default: current directory)")
    parser.add_argument("--remove", action="store_true", help="Remove this integration's config block")
    args = parser.parse_args()
    try:
        print(update(args.project.resolve(), args.remove))
    except (OSError, ValueError) as error:
        parser.exit(1, f"wiki-notes: {error}\n")


if __name__ == "__main__":
    main()
