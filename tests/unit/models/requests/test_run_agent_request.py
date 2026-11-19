"""Contract tests for interpreted single-agent input."""

import pytest
from pydantic import ValidationError

from models.api.requests.agents import RunAgentRequest


def test_accepts_flat_agent_and_preserves_omitted_spawn() -> None:
    """The request has no workflow envelope or synthesized spawn default."""
    body = RunAgentRequest(
        agent="legal", prompt="Hello", conversation_id="conversation-1"
    )
    assert body.model_dump(exclude_unset=True) == {
        "agent": "legal",
        "prompt": "Hello",
        "conversation_id": "conversation-1",
    }


def test_rejects_a_workflow_definition() -> None:
    """The agent API does not accept a workflow supplied by the caller."""
    with pytest.raises(ValidationError):
        RunAgentRequest(agent="legal", prompt="Hello", definition={})


def test_rejects_the_session_id_alias() -> None:
    """Agent requests preserve conversation identity instead of workflow grouping."""
    with pytest.raises(ValidationError):
        RunAgentRequest(agent="legal", prompt="Hello", session_id="conversation-1")
