"""Tests for SSE framing, headers, event order, and Unicode payloads."""

import json

import pytest

fastapi = pytest.importorskip("fastapi")
pytest.importorskip("bcrypt")

from fastapi import FastAPI
from fastapi.testclient import TestClient

import backend.db_utils.db_utils as database
import backend.api.routes as api_routes


def parse_sse(body):
    events = []
    for frame in body.strip().split("\n\n"):
        fields = {}
        for line in frame.splitlines():
            key, value = line.split(":", 1)
            fields[key] = value.strip()
        events.append((fields["event"], json.loads(fields["data"])))
    return events


def test_message_stream_uses_sse_frames_and_headers(postgres_url, monkeypatch):
    app = FastAPI()
    app.include_router(api_routes.router)

    with TestClient(app) as client:
        registration = client.post(
            "/api/auth/register",
            json={"username": "sse-user", "password": "correct-horse-battery"},
        ).json()
        conversation_id = registration["conversation_id"]
        headers = {"Authorization": f"Bearer {registration['access_token']}"}

        async def fake_send_message(conversation_id, payload, user):
            return {
                "answer": "这是一段会被分块返回的回答。",
                "messages": [
                    {
                        "role": "assistant",
                        "content": "这是一段会被分块返回的回答。",
                        "metadata": {"risk_level": "low"},
                    }
                ],
                "conversations": [{"conversation_id": conversation_id}],
            }

        monkeypatch.setattr(api_routes, "send_message", fake_send_message)
        response = client.post(
            f"/api/conversations/{conversation_id}/messages/stream",
            headers=headers,
            json={"content": "测试 SSE", "file_ids": []},
        )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache, no-transform"
    assert response.headers["x-accel-buffering"] == "no"

    events = parse_sse(response.text)
    assert events[0] == ("start", {"type": "start"})
    assert "".join(data["content"] for event, data in events if event == "delta") == (
        "这是一段会被分块返回的回答。"
    )
    assert events[-1][0] == "done"
    assert events[-1][1]["risk_level"] == "low"


def test_sse_event_preserves_newlines_in_json_payload():
    encoded = api_routes.sse_event("delta", {"type": "delta", "content": "a\nb"})
    assert parse_sse(encoded) == [("delta", {"type": "delta", "content": "a\nb"})]
