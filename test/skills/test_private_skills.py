import pytest
from backend.skill_runtime.permissions import catalog
from backend.skill_runtime.planner import plan


def test_private_declaration_cannot_restore_disabled_tool(monkeypatch):
    monkeypatch.setenv("AGENT_SKILLS_ENABLED", "true")
    monkeypatch.setenv("SKILL_CREATOR_ENABLED", "true")
    items = catalog()
    items["official/report-analysis"]["enabled"] = False
    items["user/demo"] = dict(
        skill_id="user/demo",
        version="1",
        origin="user",
        enabled=True,
        tools=["report_reader"],
        children=[],
        digest="x",
        definition={},
    )
    with pytest.raises(ValueError):
        plan(items, ["user/demo"], 1)


def test_composition_switch_blocks_delegation_even_with_one_root(monkeypatch):
    from fastapi import HTTPException
    from backend.skill_runtime.permissions import allowed, require_selection

    monkeypatch.setenv("AGENT_SKILLS_ENABLED", "true")
    monkeypatch.setenv("SKILL_CREATOR_ENABLED", "true")
    monkeypatch.setenv("SKILL_COMPOSITION_ENABLED", "false")
    entries = catalog()
    entry = entries["user/demo"] = dict(
        origin="user", enabled=True, children=["official/report-analysis"]
    )
    assert not allowed(entry)
    with pytest.raises(HTTPException) as rejected:
        require_selection(entries, ["user/demo"])
    assert rejected.value.status_code == 409
    monkeypatch.setenv("SKILL_COMPOSITION_ENABLED", "true")
    require_selection(entries, ["user/demo"])
