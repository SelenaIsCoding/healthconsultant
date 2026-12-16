"""Check the assembled application's authenticated routes and packaged catalog."""

import os
import shutil
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from backend import PROJECT_ROOT
from backend.app import app


ROUTES = {
    "skills": "GET",
    "skills/{scope}/{key}": "GET",
    "skills/{scope}/{key}/preferences": "PUT",
    "conversations/{cid}/skill-runs": "GET",
    "conversations/{cid}/skill-runs/{rid}/actions": "POST",
    "conversations/{conversation_id}/messages": "POST",
    "conversations/{conversation_id}/messages/stream": "POST",
    "skill-drafts": "POST",
    "skill-drafts/{did}": "GET PUT DELETE",
    "skill-drafts/{did}/publish": "POST",
    "skills/user/{sid}/versions": "GET",
    "skills/user/{sid}/rollback": "POST",
    "skills/user/{sid}": "DELETE",
}
for kind in ("plans", "facts"):
    ROUTES[f"health-{kind}"] = "GET POST"
    ROUTES[f"health-{kind}/preview"] = "POST"
    ROUTES[f"health-{kind}/{{oid}}"] = "GET PATCH DELETE"


@pytest.mark.parametrize("path,methods", ROUTES.items())
def test_registered_skill_routes_require_login(path, methods):
    import re

    path = "/api/" + path
    registered = app.openapi()["paths"][path]
    url = re.sub(r"\{[^}]+\}", "00000000-0000-4000-8000-000000000001", path)
    client = TestClient(app)
    for method in methods.split():
        assert method.lower() in registered
        response = client.request(method, url)
        assert response.status_code == 401, response.text


def test_catalog_validates_from_isolated_application_copy(tmp_path):
    root = tmp_path / "app"
    for name in ("backend", "skills"):
        shutil.copytree(
            PROJECT_ROOT / name,
            root / name,
            symlinks=True,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
    proc = subprocess.run(
        [sys.executable, "-m", "backend.skill_runtime.validate"],
        cwd=tmp_path,
        env=dict(os.environ, PYTHONPATH=str(root)),
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    assert "Validated 12 skills" in proc.stdout
