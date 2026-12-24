"""dsx-insights FastAPI app: REST evidence API + MCP streamable-HTTP endpoint.

Run:  uvicorn dsx_insights.app:app --host 0.0.0.0 --port 8095
"""
from __future__ import annotations

import secrets
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status

from dsx_insights import tools
from dsx_insights.config import settings

_mcp = None
_mcp_server_app = None


def _build_mcp():
    """Build the FastMCP server and its Starlette app (lazy, once)."""
    global _mcp, _mcp_server_app
    if _mcp_server_app is not None:
        return _mcp, _mcp_server_app
    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP(
        "dsx-insights",
        instructions=(
            "Read-only diagnostics for DSX-Connect v2. Tools return evidence "
            "envelopes: facts are measurements with provenance; gaps name "
            "missing history explicitly. Do not infer causality from a single "
            "tool result — correlate across tools and windows."
        ),
        streamable_http_path="/",
        stateless_http=True,
        json_response=True,
    )

    @mcp.tool()
    def throughput_summary(days: int = 7, integration_id: str | None = None) -> dict:
        """Per-day scan totals (verdicts, quarantines, file types) from durable aggregates."""
        return tools.throughput(days=days, integration_id=integration_id)

    @mcp.tool()
    def compare_windows(days_a: int = 7, days_b: int = 7) -> dict:
        """Two throughput windows for A/B comparison (e.g., before/after a deploy)."""
        return {
            "window_a": tools.throughput(days=days_a),
            "window_b": tools.throughput(days=days_b),
        }

    @mcp.tool()
    def latency_summary(days: int = 7) -> dict:
        """Latency evidence; reports persistence gaps until timings are stored."""
        return tools.latency(days=days)

    @mcp.tool()
    def queue_depths() -> dict:
        """RabbitMQ per-queue depths, unacked counts, and consumer counts."""
        return tools.queue_depths()

    @mcp.tool()
    def recent_jobs(hours: int = 24, limit: int = 20) -> dict:
        """Recent batch jobs with pipeline seconds, files/s, and item state counts."""
        return tools.recent_jobs(hours=hours, limit=limit)

    @mcp.tool()
    def job_detail(job_id: str) -> dict:
        """Per-job evidence: item states, verdicts, file types, and stage latency distributions."""
        return tools.job_detail(job_id)

    @mcp.tool()
    def worker_status() -> dict:
        """Management-worker heartbeats and their last-seen timestamps."""
        return tools.worker_heartbeats()

    @mcp.tool()
    def changes_in_window(days: int = 7) -> dict:
        """Deploy/config change candidates (helm revisions) in the window."""
        return tools.config_changes(days=days)

    @mcp.tool()
    def known_gaps() -> dict:
        """What history this service cannot provide — check before concluding 'no change'."""
        return tools.gaps()

    starlette_app = mcp.streamable_http_app()

    # Bearer auth middleware for the MCP transport only.
    if settings.auth_token:
        from starlette.middleware.base import BaseHTTPMiddleware
        from starlette.requests import Request as StarletteRequest
        from starlette.responses import JSONResponse as StarletteJSONResponse

        class _BearerMiddleware(BaseHTTPMiddleware):
            async def dispatch(self, request: StarletteRequest, call_next):
                header = request.headers.get("authorization", "")
                scheme, _, token = header.partition(" ")
                if scheme.lower() != "bearer" or not secrets.compare_digest(token, settings.auth_token):
                    return StarletteJSONResponse({"error": "invalid_token"}, status_code=401)
                return await call_next(request)

        starlette_app.add_middleware(_BearerMiddleware)

    _mcp = mcp
    _mcp_server_app = starlette_app
    return mcp, starlette_app


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Mounted sub-app lifespans do not run automatically; the MCP session
    # manager's task group must be started here.
    mcp, _ = _build_mcp()
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="dsx-insights", version="0.1.0", docs_url=None, redoc_url=None, lifespan=lifespan)


def require_auth(request: Request) -> None:
    if not settings.auth_token:
        return
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not secrets.compare_digest(token, settings.auth_token):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid_token")


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/insights/health", dependencies=[Depends(require_auth)])
def insights_health() -> dict[str, Any]:
    return {
        "service": "dsx-insights",
        "auth_required": bool(settings.auth_token),
        "postgres_configured": bool(settings.postgres_url),
        "rabbitmq_mgmt_configured": bool(settings.rabbitmq_mgmt_url),
    }


@app.get("/insights/throughput", dependencies=[Depends(require_auth)])
def get_throughput(
    days: int = Query(default=7, ge=1, le=settings.max_window_days),
    integration_id: str | None = Query(default=None),
) -> dict[str, Any]:
    return tools.throughput(days=days, integration_id=integration_id)


@app.get("/insights/latency", dependencies=[Depends(require_auth)])
def get_latency(
    days: int = Query(default=7, ge=1, le=settings.max_window_days),
    integration_id: str | None = Query(default=None),
) -> dict[str, Any]:
    return tools.latency(days=days, integration_id=integration_id)


@app.get("/insights/jobs", dependencies=[Depends(require_auth)])
def get_recent_jobs(
    hours: int = Query(default=24, ge=1, le=24 * settings.max_window_days),
    limit: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    return tools.recent_jobs(hours=hours, limit=limit)


@app.get("/insights/jobs/{job_id}", dependencies=[Depends(require_auth)])
def get_job_detail(job_id: str) -> dict[str, Any]:
    return tools.job_detail(job_id)


@app.get("/insights/workers", dependencies=[Depends(require_auth)])
def get_workers() -> dict[str, Any]:
    return tools.worker_heartbeats()


@app.get("/insights/queues", dependencies=[Depends(require_auth)])
def get_queues() -> dict[str, Any]:
    return tools.queue_depths()


@app.get("/insights/changes", dependencies=[Depends(require_auth)])
def get_changes(
    days: int = Query(default=7, ge=1, le=settings.max_window_days),
) -> dict[str, Any]:
    return tools.config_changes(days=days)


@app.get("/insights/gaps", dependencies=[Depends(require_auth)])
def get_gaps() -> dict[str, Any]:
    return tools.gaps()


app.mount("/mcp", _build_mcp()[1])


def main() -> None:
    import uvicorn

    uvicorn.run("dsx_insights.app:app", host="0.0.0.0", port=8095)
