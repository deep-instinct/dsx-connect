from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pathlib import Path
import logging
import uvicorn

from dsx_connect_v2.api.routes.control_plane import router as control_plane_router
from dsx_connect_v2.api.routes.execution import router as execution_router
from dsx_connect_v2.api.routes.file_gateway import router as file_gateway_router
from dsx_connect_v2.api.routes.health import router as health_router
from dsx_connect_v2.api.routes.ui import ScanResultCache, _load_operator_console_html, router as ui_router
from dsx_connect_v2.config import settings
from dsx_connect_v2.control_plane.bootstrap import bootstrap_control_plane
from dsx_connect_v2.jobs.bootstrap import bootstrap_job_bus, bootstrap_job_service
from dsx_connect_v2.jobs.dashboard import DashboardHistoryCache
from dsx_connect_v2.version import DSX_CONNECT_VERSION

_UI_ASSETS_DIR = Path(__file__).resolve().parent / "ui" / "assets"
_logger = logging.getLogger(__name__)


def _log_backend_bootstrap(name: str, result: object) -> None:
    backend = getattr(result, "backend", "unknown")
    detail = getattr(result, "detail", None)
    if backend == "memory_fallback":
        _logger.warning("dsx-connect %s auto-fallback to in-memory backend: %s", name, detail)
    else:
        _logger.info("dsx-connect %s backend=%s detail=%s", name, backend, detail)


def create_app() -> FastAPI:
    app = FastAPI(
        title="DSX-Connect",
        version=DSX_CONNECT_VERSION,
        summary="Control-plane-first implementation for DSX-Connect v2.",
    )
    bootstrap = bootstrap_control_plane()
    job_bus_bootstrap = bootstrap_job_bus()
    job_service_bootstrap = bootstrap_job_service(bootstrap, job_bus_bootstrap)
    app.state.control_plane_bootstrap = bootstrap
    app.state.control_plane_service = bootstrap.service
    app.state.job_bus_bootstrap = job_bus_bootstrap
    app.state.job_bus = job_bus_bootstrap.bus
    app.state.job_service_bootstrap = job_service_bootstrap
    app.state.job_service = job_service_bootstrap.service
    app.state.dashboard_history_cache = DashboardHistoryCache()
    app.state.scan_result_cache = ScanResultCache()
    _log_backend_bootstrap("control-plane", bootstrap)
    _log_backend_bootstrap("job-bus", job_bus_bootstrap)
    _log_backend_bootstrap("job-service", job_service_bootstrap)
    app.include_router(health_router, prefix=settings.api_prefix)
    app.include_router(control_plane_router, prefix=settings.api_prefix)
    app.include_router(execution_router, prefix=settings.api_prefix)
    app.include_router(file_gateway_router, prefix=settings.api_prefix)
    app.mount(
        f"{settings.api_prefix}/ui-static",
        StaticFiles(directory=_UI_ASSETS_DIR),
        name="dsx-connect-ui-assets",
    )
    app.include_router(ui_router, prefix=settings.api_prefix)

    @app.get("/", include_in_schema=False, response_class=HTMLResponse)
    async def root_operator_console() -> HTMLResponse:
        return HTMLResponse(_load_operator_console_html())

    return app


app = create_app()


def run() -> None:
    uvicorn.run(
        "dsx_connect_v2.app:app",
        host="127.0.0.1",
        port=8091,
        reload=False,
    )
