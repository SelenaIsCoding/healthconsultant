from .loader import ROOT, build_entry, locked_entries


def discover(root=ROOT, *, strict=False):
    entries = {}
    if root == ROOT and not strict:
        try:
            entries = {entry.name: entry for entry in locked_entries(root)}
        except (ValueError, OSError, KeyError, TypeError):
            return {}
    else:
        for folder in sorted(root.iterdir()):
            if not folder.is_dir():
                continue
            try:
                entry = build_entry(folder)
                entries[entry.name] = entry
            except (ValueError, OSError):
                if strict:
                    raise
    valid = {}
    while entries:
        ready = [e for e in entries.values() if set(e.children) <= valid.keys()]
        if not ready:
            if strict:
                raise ValueError(f"missing or cyclic dependencies: {list(entries)}")
            break
        for entry in ready:
            valid[entry.name] = entries.pop(entry.name)
    return {"official/" + name: e for name, e in valid.items()}
