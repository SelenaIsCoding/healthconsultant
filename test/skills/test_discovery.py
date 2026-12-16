import shutil
import pytest
from backend.skill_runtime.loader import ROOT, load
from backend.skill_runtime.discovery import discover


@pytest.mark.parametrize(
    "bad",
    [
        "version: bad",
        "tools: [shell]",
        "unsafe: true",
        "resources: [../file]",
        "resources: [/etc/passwd]",
        "resources: [assets/missing.md]",
        "children: [report-analysis]",
        "tools: &a [web_search]\nchildren: *a",
        "name: other",
    ],
)
def test_damaged_dependency_quarantines_parent(tmp_path, bad):
    for name in ("report-analysis", "medical-research"):
        shutil.copytree(ROOT / name, tmp_path / name)
    path = tmp_path / "medical-research" / "SKILL.md"
    path.write_text(path.read_text().replace("tools: [rag_retrieval, web_search]", bad))
    assert not discover(tmp_path)
    with pytest.raises(ValueError):
        discover(tmp_path, strict=True)


def test_resource_change_and_symlink_are_rejected(tmp_path):
    for name in ("report-analysis", "medical-research"):
        shutil.copytree(ROOT / name, tmp_path / name)
    report = discover(tmp_path)["official/report-analysis"]
    path = report.directory / "references/comparison.md"
    path.write_text("changed")
    load(report, 1)
    with pytest.raises(ValueError):
        load(report, 2)
    path.write_text("x" * 65537)
    assert "official/report-analysis" not in discover(tmp_path)
    path.unlink()
    path.symlink_to(ROOT / "report-analysis/references/comparison.md")
    assert "official/report-analysis" not in discover(tmp_path)


@pytest.mark.parametrize("damage", ["duplicate", "invalid", "digest", "absent"])
def test_locked_index_isolates_one_bad_row_and_its_dependents(
    tmp_path, monkeypatch, damage
):
    import json
    from backend.skill_runtime import discovery

    for name in ("report-analysis", "medical-research", "mental-support"):
        shutil.copytree(ROOT / name, tmp_path / name)
    rows = [
        row
        for row in json.loads((ROOT / "index.json").read_text())
        if (tmp_path / row["name"]).exists()
    ]
    target = next(row for row in rows if row["name"] == "medical-research")
    if damage == "duplicate":
        rows.append(target)
    elif damage == "invalid":
        target["tools"] = ["shell"]
    elif damage == "digest":
        target["digest"] = "0" * 64
    else:
        (tmp_path / "medical-research" / "SKILL.md").unlink()
    (tmp_path / "index.json").write_text(json.dumps(rows))
    monkeypatch.setattr(discovery, "ROOT", tmp_path)
    assert set(discover(tmp_path)) == {"official/mental-support"}
