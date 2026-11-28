"""Model-visible filesystem and submission tools for a single staged episode (stdio MCP)."""
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys

HERE = Path(__file__).resolve().parent
PRODUCT = HERE / "release/wiki-memory/wiki.py"
PROJECT_INDEX = "10-Projects/evaluation/INDEX.md"


def tool(name, desc, **fields):
    return {"name": name, "description": desc,
            "inputSchema": {"type": "object", "properties": {k: {"type": "string", "description": v}
                for k, v in fields.items()}, "required": list(fields), "additionalProperties": False}}


def definitions(phase):
    common = [
        tool("list_files", "List files in the work or memory area.", area="work or memory"),
        tool("read_file", "Read a work or memory file; relative path or wikilink.", area="work or memory", path="path"),
        tool("search_memory", "Find literal text in memory, returning matching filenames, line numbers, and lines.", query="text"),
    ]
    if phase == "solve":
        return common + [tool("ANSWER", "Submit the exact JSON text to answer.json. Finish the task after submitting.", content="JSON text")]
    return common + [
        tool("write_page", "Create or replace a Markdown page; INDEX.md is the project entry.", path="memory page", content="body"),
        tool("wiki_note", "Publish a linked topic in the project wiki.", title="one title", content="topic body"),
        tool("wiki_capture", "Capture original source evidence in the project wiki.", title="one title", content="source body"),
    ]


class Stage:
    def __init__(self, root, phase, audit):
        self.root, self.phase, self.audit = Path(root).resolve(), phase, Path(audit)
        for name in ("memory", "work"):
            area = self.root / name
            if not area.is_dir() or area.is_symlink():
                raise ValueError("invalid stage area")
            for file in area.rglob("*"):
                if file.is_symlink() or not (file.is_file() or file.is_dir()):
                    raise ValueError("invalid staged file")

    def path(self, area, name):
        if area not in ("work", "memory") or not isinstance(name, str):
            raise ValueError("Use work or memory and a relative path")
        link = name.startswith("[[") and name.endswith("]]")
        if link:
            name = name[2:-2].split("|", 1)[0].split("#", 1)[0]
        rel = PurePosixPath(name)
        if rel.is_absolute() or ".." in rel.parts or "\\" in name or not rel.parts:
            raise ValueError("Use a relative file path")
        if rel.parts[0] == area:
            rel = PurePosixPath(*rel.parts[1:])
        if not rel.parts:
            raise ValueError("Filename required")
        base = self.root / area
        target = base / rel
        if link and area == "memory" and target.suffix != ".md" and not target.is_file():
            target = Path(str(target) + ".md")
        if target.resolve() != target or not target.is_relative_to(base):
            raise ValueError("Outside stage")
        return target

    def index(self):
        page = self.path("memory", "INDEX.md")
        legacy = self.root / "memory/memory/INDEX.md"
        if page.is_file() and page.read_bytes() == b"# Project INDEX\n" and legacy.is_file() and legacy.read_bytes().strip():
            return legacy
        return page

    def record(self, name, paths=(), nonempty=False, success=True):
        info = {"tool": name, "paths": list(paths), "nonempty_memory_read": nonempty, "ok": success}
        with self.audit.open("a", encoding="utf-8") as f:
            f.write(json.dumps(info) + "\n")

    def call(self, name, args):
        available = {spec["name"]: spec["inputSchema"] for spec in definitions(self.phase)}
        if name not in available or set(args) != set(available[name]["required"]) or not all(isinstance(v,str) for v in args.values()):
            raise ValueError("Unknown tool or invalid arguments")
        if self.phase == "solve" and (self.root / "work/answer.json").exists():
            raise ValueError("Already submitted")
        paths, nonempty = [], False
        if name == "list_files":
            area = args["area"]
            if area not in ("work", "memory"):
                raise ValueError("Unknown area")
            base = self.root / area
            value = json.dumps([p.relative_to(base).as_posix() for p in sorted(base.rglob("*")) if p.is_file()])
        elif name == "read_file":
            area = args["area"]
            path = self.path(area, args["path"])
            if area == "memory" and path == self.root / "memory/INDEX.md":
                path = self.index()
            value = path.read_text(encoding="utf-8")
            if area == "memory":
                paths, nonempty = [path.relative_to(self.root / "memory").as_posix()], bool(value)
        elif name == "search_memory":
            base = self.root / "memory"
            hits = []
            for page in sorted(base.rglob("*")):
                if page.is_file():
                    for n, line in enumerate(page.read_text(encoding="utf-8").splitlines(), 1):
                        if args["query"].casefold() in line.casefold():
                            hits.append([page.relative_to(base).as_posix(), n, line])
            paths = list(dict.fromkeys(x[0] for x in hits))
            value, nonempty = json.dumps(hits, ensure_ascii=False), bool(hits)
        elif name == "ANSWER":
            # Malformed JSON is a real submission, scored by the evaluator after this session.
            with (self.root / "work/answer.json").open("x", encoding="utf-8") as f:
                f.write(args["content"])
            value = "Answer submitted. Finish this turn."
        elif name == "write_page":
            page = self.path("memory", args["path"])
            targets = [page]
            if page.name == "INDEX.md" and page in (self.root / "memory/INDEX.md", self.root / "memory" / PROJECT_INDEX):
                targets = [self.root / "memory/INDEX.md", self.root / "memory" / PROJECT_INDEX]
            for target in targets:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(args["content"], encoding="utf-8")
            value = "Saved."
        else:
            title = args["title"]
            if not title or Path(title).name != title or title in (".", "..") or title.startswith("-"):
                raise ValueError("Use one page title")
            op = {"wiki_note":"note", "wiki_capture":"capture"}[name]
            result = subprocess.run([sys.executable, "-IB", str(PRODUCT), "--vault", str(self.root / "memory"),
                                     op, "evaluation", title], input=args["content"], text=True,
                                    env={"PATH":os.defpath,"LANG":"C.UTF-8"}, check=True, capture_output=True)
            (self.root / "memory/INDEX.md").write_bytes((self.root / "memory" / PROJECT_INDEX).read_bytes())
            value = result.stdout.strip()
        self.record(name, paths, nonempty)
        return value


def main():
    stage = Stage(*sys.argv[1:])
    for line in sys.stdin:
        req = json.loads(line)
        if "id" not in req:
            continue
        method = req["method"]
        if method == "initialize":
            obj = {"protocolVersion":req["params"]["protocolVersion"], "capabilities":{"tools":{}},
                   "serverInfo":{"name":"episode","version":"1"}}
        elif method == "tools/list":
            obj = {"tools":definitions(stage.phase)}
        elif method == "tools/call":
            p = req["params"]
            try:
                result = stage.call(p["name"],p.get("arguments",{}))
                obj = {"content":[{"type":"text","text":result}]}
            except (OSError, ValueError, TypeError, subprocess.SubprocessError):
                stage.record(p.get("name","unknown"), success=False)
                obj = {"content":[{"type":"text","text":"Invalid arguments, inaccessible file, or phase already submitted."}],"isError": True}
        elif method in ("resources/list", "resources/templates/list", "prompts/list"):
            obj = {{'resources/list':'resources','resources/templates/list':'resourceTemplates','prompts/list':'prompts'}[method]:[]}
        elif method == "ping":
            obj = {}
        else:
            print(json.dumps({"jsonrpc":"2.0","id":req["id"],"error":{"code":-32601,"message":"Method not found"}}),flush=True)
            continue
        print(json.dumps({"jsonrpc":"2.0","id":req["id"],"result":obj}),flush=True)


if __name__ == "__main__":
    main()
