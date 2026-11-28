"""A small CLI for persistent, linked Markdown project notes."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import sys
from uuid import uuid4


def create(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(body, encoding="utf-8")


def link(root, path):
    return f"[[{path.relative_to(root).with_suffix('').as_posix()}]]"


def add_link(index, entry):
    if entry not in index.read_text(encoding="utf-8").splitlines():
        with index.open("a", encoding="utf-8") as out:
            out.write("\n" + entry + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", type=Path, default=Path.cwd())
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("home")
    project = commands.add_parser("project")
    project.add_argument("project")
    for name in ("capture", "note"):
        command = commands.add_parser(name)
        command.add_argument("project")
        command.add_argument("title")
        command.add_argument("--file", type=Path, help="Markdown body (default: standard input)")
        if name == "note":
            command.add_argument("--source", action="append", default=[], help="Evidence wikilink")
    commands.add_parser("read").add_argument("target", help="Vault-relative path or wikilink")
    commands.add_parser("search").add_argument("query")
    args = parser.parse_args()
    root = args.vault.resolve()
    home = root / "HOME.md"

    if args.action == "read":
        target = args.target.removeprefix("[[").removesuffix("]]").split("|", 1)[0]
        page = root / (target if target.endswith(".md") else target + ".md")
        sys.stdout.write(page.read_text(encoding="utf-8"))
        return
    if args.action == "search":
        for page in sorted(root.rglob("*.md")):
            for n, line in enumerate(page.read_text(encoding="utf-8").splitlines(), 1):
                if args.query.casefold() in line.casefold():
                    print(f"{link(root, page)}:{n}: {line}")
        return

    create(home, "# HOME\n\n## 项目\n")
    create(root / "AGENTS.md", "从 HOME.md 找到项目 INDEX。按任务查找已有笔记，需要核对时沿链接回读原文。原始材料留在 30-Sources；遇到交接、纠错或反复使用的发现时，再按需更新主题页。\n")
    if args.action == "home":
        sys.stdout.write(home.read_text(encoding="utf-8"))
        return
    folder = root / "10-Projects" / args.project
    index = folder / "INDEX.md"
    create(index, f"# {args.project}\n\n## 目标与下一步\n\n## 主题页\n")
    add_link(home, "- " + link(root, index))
    if args.action == "project":
        sys.stdout.write(index.read_text(encoding="utf-8"))
        return
    body = args.file.read_text(encoding="utf-8") if args.file else sys.stdin.read()
    if args.action == "capture":
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        page = root / "30-Sources" / args.project / f"{stamp}-{uuid4().hex}-{args.title}.md"
    else:
        page = folder / "topics" / (args.title + ".md")
        if args.source:
            body = body.rstrip() + "\n\n## 来源\n" + "".join(f"\n- {s}" for s in args.source)
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(f"# {args.title}\n\n{body.rstrip()}\n", encoding="utf-8")
    if args.action == "note":
        add_link(index, "- " + link(root, page))
    print(link(root, page))


if __name__ == "__main__":
    main()
