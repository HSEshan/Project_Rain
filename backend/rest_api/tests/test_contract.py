import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from main import app

BACKEND = Path(__file__).resolve().parents[2]
if not (BACKEND / "export_contract.py").is_file():
    pytest.skip("the image holds only rest_api", allow_module_level=True)
sys.path.insert(0, str(BACKEND))

import export_contract


def test_committed_contract():
    assert export_contract.export_contract() == export_contract.OUTPUT.read_bytes()


def test_response_defaults():
    spec = json.loads(export_contract.export_contract())
    schemas = spec["components"]["schemas"]
    assert "description" not in schemas["GuildChannelCreate"]["required"]
    assert "metadata" in schemas["Event"]["required"]
    assert "attachments" in schemas["MessageResponse"]["required"]
    assert "last_message_at" in schemas["ReadState"]["required"]
    post = spec["paths"]["/channels/{channel_id}/read"]["post"]
    schema = post["responses"]["200"]["content"]["application/json"]["schema"]
    marked = schemas[schema["$ref"].split("/")[-1]]
    assert (
        set(marked["properties"])
        == set(marked["required"])
        == {"channel_id", "last_read_seq", "unread_count"}
    )


def test_environment_independent():
    # Settings are read at import time.
    subprocess.run(
        [sys.executable, BACKEND / "export_contract.py", "--check"],
        env={
            **os.environ,
            "POSTGRES_HOST": "contract.invalid",
            "REDIS_HOST": "cache.invalid",
            "MAX_UPLOAD_BYTES": "1234567",
            "DOCS": "false",
            "ACCESS_TOKEN_MINUTES": "29",
        },
        check=True,
    )


def test_check_rejects_changes(tmp_path, monkeypatch):
    output = tmp_path / "openapi.json"
    output.write_bytes(b"{}")
    monkeypatch.setattr(export_contract, "OUTPUT", output)
    monkeypatch.setattr(sys, "argv", ["export_contract.py", "--check"])
    with pytest.raises(SystemExit, match="Run python backend/export_contract.py"):
        export_contract.main()
    assert output.read_bytes() == b"{}"


def test_response_models():
    missing = {
        route.name
        for route in app.routes
        if isinstance(route, APIRoute) and route.status_code != 204 and route.response_model is None
    }
    # Health probes and the LiveKit acknowledgement.
    assert missing == {"read_root", "disk_health", "realtime_health", "livekit_webhook"}
