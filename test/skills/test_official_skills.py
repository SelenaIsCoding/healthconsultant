from backend.skill_runtime.discovery import discover


def test_catalog_includes_eleven_consultation_flows_and_explicit_creator():
    index = discover(strict=True)
    assert len(index) == 12
    assert index["official/skill-creator"].invocation == "explicit"
