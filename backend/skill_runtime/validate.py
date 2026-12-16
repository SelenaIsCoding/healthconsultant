import json
import sys
from .loader import ROOT
from .discovery import discover


def main():
    packages = discover(strict=True)
    path = ROOT / "index.json"
    rows = [
        item.model_dump(mode="json", exclude={"directory"})
        for item in packages.values()
    ]
    old = json.loads(path.read_text()) if path.exists() else []
    for item in rows:
        if any(
            row["name"] == item["name"]
            and row["version"] == item["version"]
            and row != item
            for row in old
        ):
            raise SystemExit("Bump version: " + item["name"])
    if "--write" in sys.argv:
        path.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n")
    elif rows != old or not rows:
        raise SystemExit("Regenerate skills/index.json using --write")
    print(f"Validated {len(rows)} skills")


if __name__ == "__main__":
    main()
