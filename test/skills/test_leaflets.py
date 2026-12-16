import asyncio
from unittest.mock import AsyncMock

from backend.skills.leaflets import leaflet_note, parse_hit, requested_name

HIT = {
    "url": "https://www.xianfeng.com.cn/test",
    "raw_content": "通用名称：示例片\n【性 状】本品为白色片。\n国药准字H12345678",
}


def test_local_label_no_web():
    client = AsyncMock()
    note = asyncio.run(
        leaflet_note(
            {"search_enabled": True}, {"package_labels": {"f": ["感冒灵颗粒"]}}, client
        )
    )
    assert "Z44021019" in note and "尚未确认" in note
    client.search.assert_not_called()


def test_lookup_only_sends_product():
    client = AsyncMock()
    client.search.return_value = {"results": [HIT]}
    state = {"search_enabled": True, "user_input": "查询示例片的说明书"}
    assert requested_name(state["user_input"]) == "示例片"
    note = asyncio.run(leaflet_note(state, {}, client))
    assert "白色片" in note and HIT["url"] in note
    assert (
        client.search.await_args.kwargs["query"] == '"示例片" 药品说明书 性状 批准文号'
    )


def test_no_hit_for_untrusted_mixed_or_wrong_product():
    assert not parse_hit(dict(HIT, url="https://example.org/"), "示例片")
    assert not parse_hit(
        dict(HIT, raw_content=HIT["raw_content"] + "国药准字H87654321"), "示例片"
    )
    assert not parse_hit(HIT, "其他片")


def test_no_network_for_disabled_private_or_ambiguous():
    client = AsyncMock()
    for state, output in [
        ({"search_enabled": False, "user_input": "示例片说明书"}, {}),
        ({"search_enabled": True}, {"package_labels": {"x": ["示例片"]}}),
        ({"search_enabled": True, "user_input": "白色药片说明书"}, {}),
        ({"search_enabled": True, "user_input": "示例片说明书", "skill_plan": [1]}, {}),
    ]:
        asyncio.run(leaflet_note(state, output, client))
    client.search.assert_not_called()


def test_generic_reference_is_not_a_product_match():
    client = AsyncMock()
    url = "https://www.nmpa.gov.cn/wwwroot/otc2h/x096.htm"
    client.search.return_value = {
        "results": [{"url": url, "raw_content": "通用名：示例片\n[性状]"}]
    }
    note = asyncio.run(
        leaflet_note({"search_enabled": True, "user_input": "示例片说明书"}, {}, client)
    )
    assert url in note and "未核实" in note
