from __future__ import annotations

import argparse
import signal
import sys
from typing import Any
import uvicorn
from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ValidationError

from app.config import Config

parser = argparse.ArgumentParser(description="Start Specter tool server")
parser.add_argument("--token", required=True, help="Authentication token")
parser.add_argument("--host", default="0.0.0.0", help="Host to bind to")  # nosec
parser.add_argument("--port", type=int, required=True, help="Port to bind to")
parser.add_argument(
    "--timeout",
    type=int,
    default=120,
    help="Hard timeout in seconds for each request execution (default: 120)",
)

args = parser.parse_args()
EXPECTED_TOKEN = args.token
REQUEST_TIMEOUT = args.timeout

app = FastAPI()
security = HTTPBearer()
security_dependency = Depends(security)

active_agents: set[str] = set()

# Import tools to ensure they are registered before handling requests.
from core.tools.file_edit import file_edit_actions  # noqa: F401,E402
from core.tools.finish import finish_actions  # noqa: F401,E402
from core.tools.python import python_actions  # noqa: F401,E402
from core.tools.reporting import reporting_actions  # noqa: F401,E402
from core.tools.terminal import terminal_actions  # noqa: F401,E402
from core.tools.thinking import thinking_actions  # noqa: F401,E402


def verify_token(credentials: HTTPAuthorizationCredentials) -> str:
    if not credentials or credentials.scheme != "Bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication scheme. Bearer token required.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if credentials.credentials != EXPECTED_TOKEN:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return credentials.credentials


class ToolExecutionRequest(BaseModel):
    agent_id: str
    tool_name: str
    kwargs: dict[str, Any]


class ToolExecutionResponse(BaseModel):
    result: Any | None = None
    error: str | None = None


def _run_tool(agent_id: str, tool_name: str, kwargs: dict[str, Any]) -> Any:
    from core.tools.argument_parser import convert_arguments
    from core.tools.context import set_current_agent_id
    from core.tools.registry import get_tool_by_name

    set_current_agent_id(agent_id)

    tool_func = get_tool_by_name(tool_name)
    if not tool_func:
        raise ValueError(f"Tool '{tool_name}' not found")

    converted_kwargs = convert_arguments(tool_func, kwargs)
    result = tool_func(**converted_kwargs)
    if hasattr(result, "__await__"):
        raise RuntimeError(f"Tool '{tool_name}' returned awaitable in sync mode")
    return result


@app.post("/execute", response_model=ToolExecutionResponse)
def execute_tool(
    request: ToolExecutionRequest, credentials: HTTPAuthorizationCredentials = security_dependency
) -> ToolExecutionResponse:
    verify_token(credentials)

    agent_id = request.agent_id

    try:
        active_agents.add(agent_id)
        result = _run_tool(agent_id, request.tool_name, request.kwargs)
        return ToolExecutionResponse(result=result)

    except ValidationError as e:
        return ToolExecutionResponse(error=f"Invalid arguments: {e}")

    except (ValueError, RuntimeError, ImportError) as e:
        return ToolExecutionResponse(error=f"Tool execution error: {e}")

    except Exception as e:  # noqa: BLE001
        return ToolExecutionResponse(error=f"Unexpected error: {e}")
    finally:
        active_agents.discard(agent_id)


@app.post("/register_agent")
def register_agent(
    agent_id: str, credentials: HTTPAuthorizationCredentials = security_dependency
) -> dict[str, str]:
    verify_token(credentials)
    return {"status": "registered", "agent_id": agent_id}


@app.get("/health")
def health_check() -> dict[str, Any]:
    return {
        "status": "healthy",
        "sandbox_mode": "True",
        "environment": "sandbox",
        "auth_configured": "true" if EXPECTED_TOKEN else "false",
        "active_agents": len(active_agents),
        "agents": list(active_agents),
    }


def signal_handler(_signum: int, _frame: Any) -> None:
    if hasattr(signal, "SIGPIPE"):
        signal.signal(signal.SIGPIPE, signal.SIG_IGN)
    sys.exit(0)


if hasattr(signal, "SIGPIPE"):
    signal.signal(signal.SIGPIPE, signal.SIG_IGN)

signal.signal(signal.SIGTERM, signal_handler)
signal.signal(signal.SIGINT, signal_handler)

if __name__ == "__main__":
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
