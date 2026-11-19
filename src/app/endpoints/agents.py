"""Authenticated single-agent execution endpoint."""

from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Request, status
from fastapi.responses import JSONResponse
from pydantic import SkipValidation

from app.endpoints.workflows import submit_workflow
from authentication import get_auth_dependency
from authentication.interface import AuthTuple
from authorization.middleware import authorize
from models.api.requests.agents import RunAgentRequest
from models.config import Action

router = APIRouter(tags=["agents"])


@router.post("/agent/run", status_code=status.HTTP_202_ACCEPTED, response_model=None)
@authorize(Action.WORKFLOW_START)
async def run_agent_handler(
    request: Request,
    # Validate inside the audited pipeline so errors never echo raw inputs.
    body: Annotated[SkipValidation[RunAgentRequest], Body()],
    auth: Annotated[AuthTuple, Depends(get_auth_dependency())],
) -> dict[str, Any] | JSONResponse:
    """Build a single-agent workflow from interpreted input and submit it.

    Parameters:
        request: HTTP request carrying the resolved caller authorization.
        body: Interpreted agent fields and optional conversation identity.
        auth: Trusted caller identity from the authentication dependency.

    Returns:
        Execution identifier and initial status after accepted submission.
    """
    return await submit_workflow(request, body, auth)
