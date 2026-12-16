import hashlib
import json
import re
from pathlib import Path
from backend import PROJECT_ROOT
from .models import Entry, Manifest

ROOT = Path(PROJECT_ROOT) / "skills"


def resource_path(folder, relative):
    if relative != "SKILL.md" and not re.fullmatch(
        r"(references|assets)/[a-zA-Z0-9_-]+\.(md|txt)", relative
    ):
        raise ValueError("invalid resource")
    path = folder / relative
    if any(p.is_symlink() for p in (folder, path.parent, path)) or not path.is_file():
        raise ValueError("unsafe file")
    return path


def read(folder, relative):
    path = resource_path(folder, relative)
    limit = 40 * 1024 + 10 if relative == "SKILL.md" else 65536
    with path.open("rb") as f:
        data = f.read(limit + 1)
    if len(data) > limit or not data.strip() or b"\0" in data:
        raise ValueError("invalid file")
    return data.decode(), hashlib.sha256(data).hexdigest()


def parse(folder):
    from .validator import header

    data, digest = read(folder, "SKILL.md")
    start, front, body = data.split("---\n", 2)
    if (
        start
        or len(front.encode()) > 8192
        or not body.strip()
        or len(body.encode()) > 32768
    ):
        raise ValueError("invalid package")
    manifest = Manifest.model_validate(header(front))
    if folder.name != manifest.name:
        raise ValueError("name mismatch")
    return manifest, body, digest


def build_entry(folder):
    manifest, _, digest = parse(folder)
    hashes = (digest, *(read(folder, r)[1] for r in manifest.resources))
    return Entry(
        **manifest.model_dump(),
        directory=folder,
        hashes=hashes,
        digest=hashlib.sha256("".join(hashes).encode()).hexdigest()
    )


def load(entry, report_count=0):
    manifest, body, digest = parse(entry.directory)
    if digest != entry.hashes[0] or manifest.model_dump() != entry.model_dump(
        include=set(Manifest.model_fields)
    ):
        raise ValueError("version changed")
    resources = {}
    for name, expected in zip(manifest.resources, entry.hashes[1:], strict=True):
        if name == "references/comparison.md" and report_count < 2:
            continue
        data, actual = read(entry.directory, name)
        if actual != expected:
            raise ValueError("resource changed")
        resources[name] = data
    return dict(body=body, resources=resources)


def locked_entries(root):
    index = root / "index.json"
    if index.is_symlink() or not index.is_file():
        raise ValueError("unsafe index")
    rows = json.loads(index.read_text())
    if not isinstance(rows, list):
        raise ValueError("invalid index")
    by_name = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("name"), str):
            continue
        name = row["name"]
        if name in by_name:
            by_name[name] = None
            continue
        by_name[name] = None
        try:
            entry = Entry(directory=root / name, **row)
            if len(entry.hashes) != len(entry.resources) + 1 or any(
                not re.fullmatch("[0-9a-f]{64}", digest) for digest in entry.hashes
            ):
                continue
            if (
                hashlib.sha256("".join(entry.hashes).encode()).hexdigest()
                != entry.digest
            ):
                continue
            # Only check path metadata here. Read content on demand in load().
            for relative in ("SKILL.md", *entry.resources):
                resource_path(entry.directory, relative)
        except (OSError, ValueError, TypeError):
            continue
        by_name[name] = entry
    yield from (entry for entry in by_name.values() if entry is not None)
