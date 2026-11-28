"""Verbatim source archiving and topic navigation for a local Markdown memory."""

import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

CATALOG = "source-archive/catalog.md"
RECORDS = "source-archive/originals"
CATALOG_LINK = "[[source-archive/catalog|Source materials]]"
ENTRY = re.compile(r"^(\d+)-([0-9a-f]{64})\.md$")
LINK = re.compile(r"\[\[[^\]\n]+\]\]|\[[^\]\n]*\]\([^\s\n)]+\)")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def save(path, data):
    if path.is_file() and path.read_bytes() == data:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        temp = out.name
        try:
            out.write(data)
            out.flush()
            os.replace(temp, path)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)


def source_info(data, ordinal=None):
    text = data.decode("utf-8")
    try:
        obj = json.loads(text)
    except ValueError:
        obj = None
    own = (isinstance(obj, dict) and isinstance(obj.get("past_task"), str)
           and isinstance(obj.get("past_inputs"), dict) and "own_submission" in obj)
    title = obj.get("past_task") if own else obj.get("title") if isinstance(obj, dict) else None
    first_line = next((line.strip() for line in text.splitlines() if line.strip()), "")
    if isinstance(title, str) and title.strip():
        label = title.strip().splitlines()[0]
    elif isinstance(obj, (dict, list)) or first_line.startswith(("{", "[")):
        label = ""
    else:
        label = first_line.lstrip("# ").strip()
    # Use the first natural sentence when present. The root index links to the catalog.
    label = re.split(r"(?<=[.!?])\s+|(?<=[。！？])", label, maxsplit=1)[0].strip()
    if not title and label == text.strip():
        label = ""
    if not label:
        label = "Source material" + (f" {ordinal}" if ordinal is not None else "")
    label = " ".join(label.split()).translate(str.maketrans({"[":"［", "]":"］", "|":"｜"}))
    return "own_submission" if own else "external_material", label


def link_target(link):
    if link.startswith("[["):
        return link[2:-2].split("|", 1)[0]
    return link.rsplit("](", 1)[-1][:-1]


def unique_links(texts):
    links = {}
    for text in texts:
        for match in LINK.finditer(text):
            label = match.group(0)
            links.setdefault(link_target(label), label)
    return links


class Archive:
    """One serial project ingest. The caller owns the enclosing stage transaction."""

    def __init__(self, memory, data, indexes=("INDEX.md",)):
        self.memory = Path(memory)
        self.indexes = [self.memory / idx for idx in indexes]
        self.previous_links = unique_links(self._index_texts())
        self.kind, _ = source_info(data)
        self.sha = digest(data)
        self.sources = []
        found = None
        largest = 0
        for path in sorted((self.memory / RECORDS).glob("*.md")):
            m = ENTRY.fullmatch(path.name)
            if not m:
                continue
            source = path.read_bytes()
            if digest(source) != m[2]:
                raise ValueError("previously archived original failed its content hash")
            self.sources.append((int(m[1]), path, source))
            largest = max(largest, int(m[1]))
            if m[2] == self.sha:
                found = path
        self.created = found is None
        if self.created:
            found = self.memory / RECORDS / f"{largest+1:06d}-{self.sha}.md"
            self.sources.append((largest + 1, found, data))
        self.source = found
        self.refresh()

    def _index_texts(self):
        return [p.read_text(encoding="utf-8") if p.is_file() else "" for p in self.indexes]

    def refresh(self):
        """Restore authoritative originals and navigation after ordinary writer operations."""
        catalog = ["# Source materials", ""]
        for ordinal, path, source in sorted(self.sources):
            save(path, source)
            _, title = source_info(source, ordinal)
            target = path.relative_to(self.memory).with_suffix("").as_posix()
            catalog.append(f"- [[{target}|{title}]]")
        save(self.memory / CATALOG, ("\n".join(catalog) + "\n").encode())
        texts = self._index_texts()
        linked = dict(self.previous_links)
        linked.update(unique_links(texts))
        linked.setdefault(link_target(CATALOG_LINK), CATALOG_LINK)
        page = next((text for text in texts if text.strip()), "# Project INDEX\n")
        visible = unique_links([page])
        missing = [label for target, label in linked.items() if target not in visible]
        if missing:
            page = page.rstrip() + "\n\n" + "\n".join("- " + label for label in missing) + "\n"
        for path in self.indexes:
            save(path, page.encode("utf-8"))

    def receipt(self):
        return {"kind":self.kind, "source_path":self.source.relative_to(self.memory).as_posix(),
                "source_sha256":self.sha, "catalog_path":CATALOG,
                "catalog_sha256":digest((self.memory / CATALOG).read_bytes()),
                "index_sha256":digest(self.indexes[0].read_bytes()), "source_count":len(self.sources),
                "created":self.created}
