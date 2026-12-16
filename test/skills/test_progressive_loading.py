from backend.skill_runtime.discovery import discover
from backend.skill_runtime.loader import load


def test_comparison_rules_are_only_loaded_for_multiple_reports():
    report = discover()["official/report-analysis"]
    assert "body" not in report.public()
    assert list(load(report, 1)["resources"]) == ["assets/summary.md"]
    assert "references/comparison.md" in load(report, 2)["resources"]


def test_catalog_does_not_read_bodies_and_one_report_skips_comparison(monkeypatch):
    from backend.skill_runtime import loader

    reads = []
    original = loader.read

    def observe(folder, relative):
        reads.append((folder.name, relative))
        return original(folder, relative)

    monkeypatch.setattr(loader, "read", observe)
    report = discover()["official/report-analysis"]
    assert reads == []
    load(report, 1)
    assert reads == [
        ("report-analysis", "SKILL.md"),
        ("report-analysis", "assets/summary.md"),
    ]
