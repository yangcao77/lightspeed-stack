"""HTTP tests for the dedicated single-agent endpoint."""

import asyncio
import json
import logging
from typing import Any

import pytest
from cloud_agents.workflow.executor.base import WorkflowStatus
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pytest_mock import MockerFixture

from app.endpoints import agent, workflows
from models.api.requests.agents import RunWorkflowRequest
from models.config import Action, WorkflowEngineConfiguration
from tests.unit.utils.auth_helpers import mock_authorization_resolvers
from workflow.streaming import WorkflowTextChannel


def payload(provider: str = "openai") -> dict[str, Any]:
    """Return a single mapped agent submission without credentials."""
    return {
        "agent": "legal",
        "prompt": "Hello",
        "instructions": "Legal instructions",
        "spawn": "none",
        "inference_provider": {"name": provider, "model": "test-model"},
        "conversation_id": "conversation-1",
    }


@pytest.fixture(name="submission")
def submission_fixture(mocker: MockerFixture) -> Any:
    """Keep real validation while replacing the external execution consumer."""
    mock_authorization_resolvers(mocker)
    cfg = mocker.patch("app.endpoints.workflows.configuration")
    cfg.workflow_engine_configuration = WorkflowEngineConfiguration(enabled=True)
    cfg.inference.default_provider = "openai"
    cfg.inference.default_model = "test-model"
    cfg.spawner_configuration = None
    cfg.mcp_servers = []
    mocker.patch("app.endpoints.workflows.check_configuration_loaded")
    executor = mocker.AsyncMock()
    executor.start.return_value = "wf-agent-1"
    mocker.patch("app.endpoints.workflows._get_executor", return_value=executor)
    return executor


@pytest.fixture(name="client")
def client_fixture() -> TestClient:
    """Mount the public route under its real API prefix."""
    app = FastAPI()
    app.include_router(agent.router, prefix="/v1")
    app.include_router(workflows.router, prefix="/v1")
    return TestClient(app)


def test_agent_translates_before_workflow_submission(
    client: TestClient, mocker: MockerFixture
) -> None:
    """Only the translated workflow and its metadata reach shared submission."""
    mock_authorization_resolvers(mocker)
    submit = mocker.patch.object(agent, "submit_workflow")
    submit.return_value = {"workflow_id": "wf-1", "status": "running"}
    response = client.post("/v1/agent/run", json=payload())
    assert response.status_code == 202
    submit.assert_awaited_once()
    workflow = submit.await_args.args[1]
    assert isinstance(workflow, RunWorkflowRequest)
    assert workflow.definition["spec"]["steps"][0]["agent"] == "legal"
    assert submit.await_args.kwargs["metadata"] == {"conversation_id": "conversation-1"}


def test_new_endpoint_submits_with_trusted_identity(
    client: TestClient, submission: Any
) -> None:
    """The agent route reaches the shared pipeline without an HTTP workflow hop."""
    response = client.post("/v1/agent/run?user_id=user:default/alice", json=payload())
    assert response.status_code == 202
    assert response.json() == {"workflow_id": "wf-agent-1", "status": "running"}
    sent = submission.start.await_args.args[0]
    assert sent["user_id"] == "user:default/alice"
    assert sent["conversation_id"] == "conversation-1"
    assert "session_id" not in sent
    assert sent["definition"]["spec"]["steps"][0]["prompt"] == "Hello"


@pytest.mark.parametrize(
    "field",
    [
        "definition",
        "session_id",
        "provider",
        "steps",
        "name",
        "type",
        "output_key",
        "sandbox_image",
        "approval_policy",
        "mcp_servers",
        "handoffs",
    ],
)
def test_agent_endpoint_rejects_workflow_and_capability_overrides(
    client: TestClient, submission: Any, field: str
) -> None:
    """Only interpreted agent fields can enter through this endpoint."""
    body = payload()
    body[field] = {"credentials_secret": "forbidden"}
    assert client.post("/v1/agent/run", json=body).status_code == 422
    submission.start.assert_not_awaited()


def test_legal_provider_is_not_claimed_supported(
    client: TestClient, submission: Any
) -> None:
    """A compound Catalog model string is not an approved executor provider."""
    response = client.post("/v1/agent/run", json=payload("vertex/gemini"))
    assert response.status_code == 422
    submission.start.assert_not_awaited()


@pytest.mark.parametrize("include_credential", [False, True])
def test_rejected_definition_is_sanitized_and_audited(
    client: TestClient,
    submission: Any,
    caplog: pytest.LogCaptureFixture,
    include_credential: bool,
) -> None:
    """Invalid single-agent submissions never echo sensitive input."""
    caplog.set_level(logging.INFO)
    body = payload()
    body["prompt"] = "SENSITIVE_PROMPT"
    body["definition"] = {"prompt": "SENSITIVE_PROMPT"}
    if include_credential:
        body["inference_provider"]["api_key"] = "SENSITIVE_CREDENTIAL"
    response = client.post("/v1/agent/run", json=body)
    assert response.status_code == 422
    assert "SENSITIVE_PROMPT" not in response.text
    assert "SENSITIVE_CREDENTIAL" not in response.text
    audits = [
        r.getMessage() for r in caplog.records if r.name.endswith("workflow.audit")
    ]
    assert len(audits) == 1
    assert json.loads(audits[0])["event"] == "workflow_denied"
    assert "SENSITIVE_PROMPT" not in audits[0]
    assert "SENSITIVE_CREDENTIAL" not in audits[0]
    submission.start.assert_not_awaited()


def test_step_provider_overrides_configured_run_defaults(
    client: TestClient, submission: Any
) -> None:
    """An agent request needs only the selected step's inference provider."""
    cfg = workflows.configuration
    cfg.inference.default_provider = "anthropic"
    cfg.inference.default_model = "configured-default-model"
    body = payload()
    assert "provider" not in body
    response = client.post("/v1/agent/run", json=body)
    assert response.status_code == 202
    sent = submission.start.await_args.args[0]
    assert sent["provider"]["name"] == "openai"
    assert sent["provider"]["model"] == "test-model"
    assert sent["definition"]["spec"]["steps"][0]["inference_provider"] == {
        "name": "openai",
        "model": "test-model",
    }


def test_step_provider_is_resolved_through_the_governed_catalog(
    client: TestClient, submission: Any
) -> None:
    """Nested selection retains the same operator catalog enforcement."""
    workflows.configuration.workflow_engine_configuration = (
        WorkflowEngineConfiguration.model_validate(
            {
                "enabled": True,
                "providers": [
                    {
                        "name": "selected-openai",
                        "executor_type": "openai",
                        "allowed_models": ["test-model"],
                    },
                    {"name": "configured-claude", "executor_type": "anthropic"},
                ],
                "default_provider": "configured-claude",
                "default_model": "configured-default-model",
            }
        )
    )
    response = client.post("/v1/agent/run", json=payload("selected-openai"))
    assert response.status_code == 202
    sent = submission.start.await_args.args[0]
    assert sent["provider"] == {"name": "openai", "model": "test-model"}
    assert sent["authz_context"]["provider"] == "selected-openai"


def test_controller_builds_one_workflow_from_flat_agent_info(
    client: TestClient, submission: Any
) -> None:
    """Workflow-owned fields are supplied by LCore, not by RHDH."""
    body = payload()
    body["tools"] = ["search"]
    body["output_schema"] = {"type": "object"}
    response = client.post("/v1/agent/run", json=body)
    assert response.status_code == 202
    submission.start.assert_awaited_once()
    sent = submission.start.await_args.args[0]
    assert sent["definition"] == {
        "apiVersion": "v1",
        "kind": "AgentWorkflow",
        "metadata": {"name": "legal"},
        "spec": {
            "steps": [
                {
                    "agent": "legal",
                    "prompt": "Hello",
                    "instructions": "Legal instructions",
                    "spawn": "none",
                    "tools": ["search"],
                    "output_schema": {"type": "object"},
                    "inference_provider": {"name": "openai", "model": "test-model"},
                    "name": "agent",
                    "type": "agent",
                    "output_key": "result",
                }
            ]
        },
    }
    assert sent["conversation_id"] == "conversation-1"
    assert "session_id" not in sent


def test_agent_openapi_contract(client: TestClient) -> None:
    """Document the interpreted agent request and the accepted workflow response."""
    document = client.get("/openapi.json").json()
    operation = document["paths"]["/v1/agent/run"]["post"]
    schema = operation["requestBody"]["content"]["application/json"]["schema"]
    assert set(schema["required"]) == {"agent", "prompt"}
    assert schema["properties"]["agent"]["type"] == "string"
    assert "inference_provider" in schema["properties"]
    assert "definition" not in schema["properties"]
    assert "conversation_id" in schema["properties"]
    assert "session_id" not in schema["properties"]
    assert schema["additionalProperties"] is False
    accepted = operation["responses"]["202"]["content"]["application/json"]["schema"]
    assert accepted["$ref"] == "#/components/schemas/RunAgentResponse"
    response_schema = document["components"]["schemas"]["RunAgentResponse"]
    assert set(response_schema["required"]) == {"workflow_id", "status"}


def test_non_object_agent_input_is_sanitized_and_audited(
    client: TestClient, submission: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """Malformed JSON bodies cannot echo private prompts or bypass denial auditing."""
    caplog.set_level(logging.INFO)
    response = client.post("/v1/agent/run", json=["SENSITIVE_PROMPT"])
    assert response.status_code == 422
    assert "SENSITIVE_PROMPT" not in response.text
    audits = [r for r in caplog.records if r.name.endswith("workflow.audit")]
    assert len(audits) == 1
    assert json.loads(audits[0].getMessage())["event"] == "workflow_denied"
    submission.start.assert_not_awaited()


def test_controller_preserves_omitted_spawn(
    client: TestClient, submission: Any, mocker: MockerFixture
) -> None:
    """Workflow construction keeps omission for Cloud Agents to resolve."""
    workflows.configuration.spawner_configuration = mocker.Mock(
        sandbox_image="test-sandbox:latest"
    )
    body = payload()
    body.pop("spawn")
    response = client.post("/v1/agent/run", json=body)
    assert response.status_code == 202
    sent = submission.start.await_args.args[0]
    assert "spawn" not in sent["definition"]["spec"]["steps"][0]


def test_agent_preserves_catalog_model_config(
    client: TestClient, submission: Any
) -> None:
    """The workflow step owns the settings for its selected inference provider."""
    body = payload()
    body["inference_provider"]["modelConfig"] = {"temperature": 0, "maxTokens": 512}
    response = client.post("/v1/agent/run", json=body)
    assert response.status_code == 202
    sent = submission.start.await_args.args[0]
    assert "model_config" not in sent
    assert sent["definition"]["spec"]["steps"][0]["inference_provider"] == {
        "name": "openai",
        "model": "test-model",
        "modelConfig": {"temperature": 0, "maxTokens": 512},
    }


@pytest.mark.parametrize(
    "settings", [{"maxTokens": 1.5}, {"temperature": -1}, {"maxTokens": "512"}]
)
def test_agent_rejects_invalid_model_config(
    client: TestClient, submission: Any, settings: dict[str, Any]
) -> None:
    """Reject invalid settings without dispatching a workflow."""
    body = payload()
    body["inference_provider"]["modelConfig"] = settings
    response = client.post("/v1/agent/run", json=body)
    assert response.status_code == 422
    assert response.json()["detail"]["validation_errors"][0]["loc"][:2] == [
        "inference_provider",
        "modelConfig",
    ]
    submission.start.assert_not_awaited()


@pytest.mark.parametrize("route", ["/v1/agent/run", "/v1/workflows/run"])
def test_run_streams_answer_and_terminal_result(
    route: str, client: TestClient, submission: Any, mocker: MockerFixture
) -> None:
    """Either controller sends buffered and in-flight deltas before the stored outcome."""
    body = payload()
    if route == "/v1/workflows/run":
        body = {
            "definition": {
                "apiVersion": "v1",
                "kind": "AgentWorkflow",
                "metadata": {"name": "legal"},
                "spec": {
                    "steps": [
                        {
                            "name": "agent",
                            "type": "agent",
                            "spawn": "none",
                            "prompt": "Hello",
                        }
                    ]
                },
            }
        }
    body["streaming"] = True
    mocker.patch("workflow.streaming._STATUS_INTERVAL", 0.01)
    result = {"result": {"status": "completed", "output": {"response": "Hello"}}}

    async def start(workflow_input: dict[str, Any], *, on_text: Any) -> str:
        """Emit text before returning the receipt to cover fast model calls."""
        assert "streaming" not in workflow_input["definition"]["spec"]["steps"][0]
        await on_text("result", 1, "He")
        return "wf-stream"

    async def get_status(workflow_id: str) -> WorkflowStatus:
        """Race the last delta against the final status read."""
        await submission.start.await_args.kwargs["on_text"]("result", 1, "llo")
        return WorkflowStatus(workflow_id, "completed", steps=result, is_terminal=True)

    submission.start.side_effect = start
    submission.get_status.side_effect = get_status
    response = client.post(route, json=body)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    frames = [
        json.loads(line[6:])
        for line in response.iter_lines()
        if line.startswith("data: ")
    ]
    assert [f["event"] for f in frames] == [
        "workflow.started",
        "response.delta",
        "response.delta",
        "workflow.completed",
    ]
    assert [f["data"]["delta"] for f in frames[1:3]] == ["He", "llo"]
    assert all(f["data"]["workflow_id"] == "wf-stream" for f in frames)
    assert frames[-1]["data"]["steps"] == result
    submission.start.assert_awaited_once()


def test_stream_requires_permission_to_view_answer(
    client: TestClient, submission: Any, mocker: MockerFixture
) -> None:
    """A caller who can only start workflows cannot read model text through the stream."""
    resolvers = mocker.patch("authorization.middleware.get_authorization_resolvers")
    roles, access = mocker.AsyncMock(), mocker.Mock()
    roles.resolve_roles.return_value = set()
    access.check_access.return_value = True
    access.get_actions.return_value = {Action.WORKFLOW_START}
    resolvers.return_value = roles, access
    response = client.post("/v1/agent/run", json={**payload(), "streaming": True})
    assert response.status_code == 403
    submission.start.assert_not_awaited()
    assert (
        client.post("/v1/agent/run", json={**payload(), "streaming": False}).status_code
        == 202
    )
    assert submission.start.await_args.kwargs == {}


@pytest.mark.parametrize("value", ["true", 1, None])
def test_streaming_requires_boolean(
    client: TestClient, submission: Any, value: Any
) -> None:
    """Reject ambiguous streaming options before starting a workflow."""
    assert (
        client.post("/v1/agent/run", json={**payload(), "streaming": value}).status_code
        == 422
    )
    submission.start.assert_not_awaited()


@pytest.mark.parametrize("status", ["paused", "failed", "cancelled"])
def test_stream_closes_with_persisted_workflow_status(
    client: TestClient, submission: Any, mocker: MockerFixture, status: str
) -> None:
    """Paused and unsuccessful workflows have explicit final frames."""
    mocker.patch("workflow.streaming._STATUS_INTERVAL", 0.01)
    submission.get_status.return_value = WorkflowStatus(
        "wf-agent-1", status, is_terminal=status != "paused"
    )
    response = client.post("/v1/agent/run", json={**payload(), "streaming": True})
    last = json.loads(response.text.rstrip().splitlines()[-1][6:])
    assert last == {
        "event": "workflow." + status,
        "data": {"workflow_id": "wf-agent-1", "status": status, "steps": {}},
    }


def test_status_lookup_error_ends_stream_without_private_details(
    client: TestClient, submission: Any, mocker: MockerFixture
) -> None:
    """A post-start failure leaves the workflow ID usable for status retrieval."""
    mocker.patch("workflow.streaming._STATUS_INTERVAL", 0.01)
    submission.get_status.side_effect = RuntimeError("PRIVATE_STATUS_DETAILS")
    response = client.post("/v1/agent/run", json={**payload(), "streaming": True})
    assert '"event": "stream.error"' in response.text
    assert "PRIVATE_STATUS_DETAILS" not in response.text
    assert submission.start.await_count == 1


@pytest.mark.asyncio
async def test_disconnect_releases_a_blocked_producer() -> None:
    """The workflow can finish independently if the SSE reader disconnects."""
    channel = WorkflowTextChannel()
    async with asyncio.timeout(1):
        for _ in range(int(channel.receiver.statistics().max_buffer_size)):
            await channel.on_text("result", 1, "delta")
        pending = asyncio.create_task(channel.on_text("result", 1, "blocked"))
        await asyncio.sleep(0)
        assert not pending.done()
        channel.close()
        await pending
        await channel.on_text("result", 1, "after disconnect")
