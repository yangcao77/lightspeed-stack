"""Response returned when LCore accepts a single-agent workflow."""

from typing import Literal

from models.api.responses.successful.bases import AbstractSuccessfulResponse


class RunAgentResponse(AbstractSuccessfulResponse):
    """Identifier and initial status of the submitted workflow."""

    workflow_id: str
    status: Literal["running"]
