import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic import ValidationError

from backend.agents import vision
from backend.schemas import MessagePayload
from backend.workflow.nodes import validate_evidence


def test_photo_authorization_only_for_selected_files():
    assert not MessagePayload(content="看图", file_ids=["a"]).vision_file_ids
    with pytest.raises(ValidationError):
        MessagePayload(content="看图", file_ids=["a"], vision_file_ids=["b"])


def test_photo_description_becomes_attachment_evidence(monkeypatch):
    monkeypatch.setenv("OPENAI_API_BASE", "https://api.siliconflow.cn/v1")
    monkeypatch.delenv("VISION_MODEL", raising=False)
    monkeypatch.setattr("backend.storage.minio.read_object", lambda uri: b"test")
    api = MagicMock()
    api._aask = AsyncMock(return_value="蓝色")
    monkeypatch.setattr(vision, "OpenaiApi", lambda: api)
    photo = dict(file_id="a", storage_uri="private", mime_type="image/png")
    result = asyncio.run(vision.describe_photo(photo, "颜色？"))
    call = api._aask.await_args
    assert call.kwargs["model"] == "Qwen/Qwen3-VL-8B-Instruct"
    assert call.args[0][0]["image_url"]["url"] == "data:image/png;base64,dGVzdA=="
    state = asyncio.run(validate_evidence({"photo_descriptions": [result]}))
    evidence, = state["evidences"]
    assert evidence.file_id == "a"
    assert evidence.excerpt == "蓝色"


def test_photo_not_sent_to_other_provider(monkeypatch):
    monkeypatch.setenv("OPENAI_API_BASE", "https://example.org/v1")
    with pytest.raises(ValueError):
        asyncio.run(vision.describe_photo({}, "颜色？"))


def test_general_photo_uses_existing_evidence_without_tool_call():
    from types import SimpleNamespace

    from backend.schemas import TaskLabel
    from backend.workflow.autonomous import decide_next_action

    state = {
        "user_input": "请描述这张照片的主要颜色。",
        "photo_descriptions": [{"file_id": "a", "text": "蓝色"}],
        "route_result": SimpleNamespace(
            primary_label=TaskLabel.GENERAL_CHAT, task_labels=[TaskLabel.GENERAL_CHAT]
        ),
    }
    assert asyncio.run(decide_next_action(state))["next_action"] == "answer"
