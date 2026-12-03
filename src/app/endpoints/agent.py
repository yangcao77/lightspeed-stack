"""Authenticated single-agent execution endpoint."""

from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Request, status
from fastapi.responses import JSONResponse
from pydantic import SkipValidation, ValidationError

from app.endpoints.workflows import audit_submission_denied, submit_workflow
from authentication import get_auth_dependency
from authentication.interface import AuthTuple
from authorization.middleware import authorize
from models.api.requests.agents import RunAgentRequest, RunWorkflowRequest
from models.api.responses.successful.agents import RunAgentResponse
from models.config import Action
from workflow.audit import AuditReason, json_pointer
from workflow.streaming import STREAM_RESPONSES, WorkflowStreamingResponse
from workflow.submission_guard import SubmissionRejected

router = APIRouter(tags=["agents"])


def _agent_to_workflow_request(
    raw: Any,
) -> tuple[RunWorkflowRequest, dict[str, Any]]:
    """Validate interpreted agent input and construct one workflow.

    Parameters:
        raw: Agent request before any workflow representation exists.

    Returns:
        The internal workflow request and agent run metadata.

    Raises:
        SubmissionRejected: Sanitized input errors, audited by the caller.
    """
    try:
        body = RunAgentRequest.model_validate(raw)
    except ValidationError as exc:
        errors = [
            {"loc": err["loc"], "type": err["type"]}
            for err in exc.errors(
                include_url=False, include_input=False, include_context=False
            )
        ]
        raise SubmissionRejected(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            {"validation_errors": errors},
            reasons=(AuditReason.SHAPE_INVALID,),
            paths=[json_pointer(*error["loc"]) for error in errors],
        ) from None
    step = body.model_dump(
        exclude_unset=True,
        exclude={"conversation_id", "inference_provider", "streaming"},
    )
    provider = None
    agent_metadata: dict[str, Any] = {}
    if body.conversation_id is not None:
        agent_metadata["conversation_id"] = body.conversation_id
    if body.inference_provider is not None:
        selection = body.inference_provider
        provider = {"name": selection.name, "model": selection.model}
        step["inference_provider"] = selection.model_dump(
            by_alias=True, exclude_none=True
        )
    step.update(name="agent", type="agent", output_key="result")
    return (
        RunWorkflowRequest(
            definition={
                "apiVersion": "v1",
                "kind": "AgentWorkflow",
                "metadata": {"name": body.agent},
                "spec": {"steps": [step]},
            },
            provider=provider,
            sandbox_image=None,
            approval_policy=None,
            session_id=None,
            streaming=body.streaming,
        ),
        agent_metadata,
    )


@router.post(
    "/agent/run",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=RunAgentResponse,
    responses=STREAM_RESPONSES,
)
@authorize(Action.WORKFLOW_START)
async def run_agent_handler(
    request: Request,
    # Validate inside the audited pipeline so errors never echo raw inputs.
    body: Annotated[SkipValidation[RunAgentRequest], Body()],
    auth: Annotated[AuthTuple, Depends(get_auth_dependency())],
) -> dict[str, Any] | JSONResponse | WorkflowStreamingResponse:
    """Build a single-agent workflow from interpreted input and submit it.

    Parameters:
        request: HTTP request carrying the resolved caller authorization.
        body: Interpreted agent fields and optional conversation identity.
        auth: Trusted caller identity from the authentication dependency.

    Returns:
        Event stream when requested, otherwise the execution ID and initial status.
    """
    try:
        workflow, metadata = _agent_to_workflow_request(body)
    except SubmissionRejected as exc:
        audit_submission_denied(request, auth[0], exc)
        raise
    # TODO(RHIDP-18454): Use auth[0] and conversation_id to load prior turns into the run
    # and append the completed turn to that owner's conversation.
    return await submit_workflow(request, workflow, auth, metadata=metadata)
