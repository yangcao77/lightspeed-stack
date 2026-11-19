"""HTTP contract for the local receive-only development server."""

import logging

from fastapi.testclient import TestClient
from pytest import LogCaptureFixture

from app.receive_only import app


def test_receives_logs_and_echoes_without_a_workflow(caplog: LogCaptureFixture) -> None:
    """The development endpoint logs and echoes the exact transported body."""
    caplog.set_level(logging.INFO, logger="uvicorn.error")
    payload = {
        "conversation_id": "conversation-1",
        "agent": "legal",
        "prompt": "Hello",
        "inference_provider": {"name": "openai", "model": "test-model"},
    }
    response = TestClient(app).post(
        "/v1/agent/run?user_id=user:default/alice", json=payload
    )
    assert response.status_code == 200
    assert response.json() == {
        "mode": "receive-only",
        "workflow_created": False,
        "received": {
            "method": "POST",
            "path": "/v1/agent/run",
            "query": {"user_id": "user:default/alice"},
            "body": payload,
        },
    }
    assert "received_agent_request=" in caplog.text
    assert '"prompt": "Hello"' in caplog.text


def test_workflow_submission_is_not_mounted() -> None:
    """The development server cannot start workflows through another route."""
    assert TestClient(app).post("/v1/workflows/run", json={}).status_code == 404
