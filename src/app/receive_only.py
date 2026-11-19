"""Local receive-only development app; never imports or starts workflow execution.

Run with: uv run uvicorn app.receive_only:app --app-dir src --host 127.0.0.1 --port 8090
"""

import json
import logging
from typing import Any

from fastapi import FastAPI, Request

logger = logging.getLogger("uvicorn.error")
app = FastAPI(title="LCore receive-only development receiver")


@app.post("/v1/agent/run")
async def receive_agent_request(request: Request) -> dict[str, Any]:
    """Log and echo the transported JSON without invoking the real controller.

    Parameters:
        request: Incoming development request.

    Returns:
        The received request and an explicit no-workflow marker.
    """
    received = {
        "method": request.method,
        "path": request.url.path,
        "query": dict(request.query_params),
        "body": await request.json(),
    }
    logger.info("received_agent_request=%s", json.dumps(received))
    return {"mode": "receive-only", "workflow_created": False, "received": received}
