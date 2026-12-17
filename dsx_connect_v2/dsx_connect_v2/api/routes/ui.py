from __future__ import annotations

import asyncio
import json
import hashlib
from collections import OrderedDict
from threading import Lock
from time import monotonic
import re
import ssl
import statistics
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal
from urllib import error as urllib_error
from urllib import parse as urllib_parse
from urllib import request as urllib_request

from fastapi import BackgroundTasks, APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field, field_validator

from dsx_connect_v2.api.dependencies import get_control_plane_service
from dsx_connect_v2.api.job_service_dependencies import get_job_service
from dsx_connect_v2.config import settings
from dsx_connect_v2.control_plane.config_models import parse_integration_runtime_config, resolve_policy_runtime_config
from dsx_connect_v2.control_plane.models import (
    ConnectorInstanceRecord,
    IntegrationCreate,
    IntegrationRecord,
    IntegrationUpdate,
    ProtectedScopeCreate,
    ProtectedScopeRecord,
    ProtectedScopeUpdate,
    utcnow,
)
from dsx_connect_v2.control_plane.service import ControlPlaneService
from dsx_connect_v2.control_plane.discovery_settings import DiscoverySettings
from dsx_connect_v2.jobs.daily_aggregates import DailyAggregateStore, ManagementSettings
from dsx_connect_v2.control_plane.discovery_transport import (
    _build_connector_assets_url, _fetch_connector_assets, _connector_asset_endpoint,
    _default_asset_type_for_platform, _effective_asset_type,
)
from dsx_connect_v2.control_plane.scan_schedules import ScanSchedule, ScanScheduleSettings, ScanScheduleStore
from dsx_connect_v2.control_plane import bulk_protection
from dsx_connect_v2.jobs.models import (
    BatchJobRecord,
    BatchJobSubmitRequest,
    JobItemRecord,
    JobItemSummary,
    JobRecord,
    StageUpdateRequest,
)
from dsx_connect_v2.jobs.service import JobService
from dsx_connect_v2.version import DSX_CONNECT_VERSION

router = APIRouter(prefix="/ui", tags=["ui"])


DASHBOARD_WIDGET_SOURCES = {
    'dashboard-throughput': ['history'],
    'dashboard-backlog': ['history'],
    'dashboard-latency': ['history'],
    'dashboard-worker-time': ['worker_time'],
    'dashboard-dsxa-time': ['dsxa_time'],
    'dashboard-job-duration': ['history'],
    'dashboard-job-activity': ['history'],
    'dashboard-under-load': ['history'],
    'dashboard-history': ['history'],
    'dashboard-quarantine': ['history'],
    'dashboard-types': ['history'],
    'dashboard-kpis': ['overview', 'connectors'],
    'dashboard-coverage': ['coverage'],
    'dashboard-work': ['overview'],
    'dashboard-outcomes': ['results'],
    'dashboard-attention': ['overview', 'results', 'connectors', 'scanner'],
    'dashboard-connectors': ['connectors'],
    'dashboard-jobs': ['overview', 'results'],
}


@router.get("/dashboard/changes")
def dashboard_widget_changes(
    response: Response,
    widgets: list[str] = Query(default=[], max_length=32),
    days: int = Query(default=7),
    integration_id: str | None = None,
    job_service: JobService = Depends(get_job_service),
    control_plane: ControlPlaneService = Depends(get_control_plane_service),
) -> dict:
    if days not in {1, 7, 30}:
        raise HTTPException(422, "days must be 1, 7, or 30")
    if any(widget not in DASHBOARD_WIDGET_SOURCES for widget in widgets):
        raise HTTPException(422, "Unknown dashboard widget")
    response.headers["Cache-Control"] = "private, no-store"
    requested = sorted(set(widgets))
    sources = {source for widget in requested for source in DASHBOARD_WIDGET_SOURCES[widget]}
    now = datetime.now(timezone.utc)
    signals = {}
    if sources & {"history", "worker_time", "dsxa_time", "overview", "results"}:
        since = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=2 * days + 1)
        revision = job_service.repo.dashboard_revision(since, integration_id)
        signals.update(history=(revision, now.strftime("%Y-%m-%dT%H:%M")),
                       worker_time=("all-files-v2", revision, now.strftime("%Y-%m-%dT%H" if days == 1 else "%Y-%m-%d")),
                       dsxa_time=("all-files-v1", revision, now.strftime("%Y-%m-%dT%H" if days == 1 else "%Y-%m-%d")),
                       overview=revision, results=revision)
    if sources & {"overview", "connectors", "results"}:
        integrations = sorted((row.model_dump_json() for row in control_plane.list_integrations()))
        scopes = sorted((row.model_dump_json() for row in control_plane.list_scopes()))
        if "overview" in sources:
            signals["overview"] = (signals["overview"], integrations, scopes)
        if "results" in sources:
            signals["results"] = (signals["results"], integrations, scopes)
        if "connectors" in sources:
            instances = sorted(row.model_dump_json() for row in control_plane.list_connector_instances())
            signals["connectors"] = (integrations, scopes, instances, int(now.timestamp()) // 30)
    if "coverage" in sources:
        from dsx_connect_v2.control_plane.coverage import ProtectionCoverageStore
        db_url = getattr(control_plane.repo, "db_url", None)
        revision = ProtectionCoverageStore(db_url).revision(integration_id) if db_url else (
            sorted(row.model_dump_json() for row in control_plane.list_scopes(integration_id=integration_id)),
            sorted(row.model_dump_json() for row in control_plane.list_integrations()
                   if not integration_id or row.integration_id == integration_id))
        signals["coverage"] = (revision, int(now.timestamp()) // 60, settings.scan_scheduler_enabled)
    if "scanner" in sources:
        # External health may change without a database write.
        signals["scanner"] = int(now.timestamp()) // 15
    versions = {}
    for widget in requested:
        dependencies = DASHBOARD_WIDGET_SOURCES[widget]
        content = ("dashboard-v1", days, integration_id, [(source, signals[source]) for source in dependencies])
        versions[widget] = {"revision": hashlib.sha256(json.dumps(content).encode()).hexdigest(),
                            "sources": dependencies}
    source_versions = {source: hashlib.sha256(json.dumps(
        ("dashboard-source-v1", days, integration_id, signals[source]),
    ).encode()).hexdigest() for source in sources}
    return {"widgets": versions, "sources": source_versions}


@router.get("/dashboard/coverage")
def dashboard_protection_coverage(
    days: int = Query(default=7),
    integration_id: str | None = None,
    control_plane: ControlPlaneService = Depends(get_control_plane_service),
) -> dict:
    if days not in {1, 7, 30}:
        raise HTTPException(422, "days must be 1, 7, or 30")
    from dsx_connect_v2.control_plane.coverage import ProtectionCoverageStore, coverage_history
    db_url = getattr(control_plane.repo, "db_url", None)
    if db_url:
        data = ProtectionCoverageStore(db_url).history(days, integration_id)
        data["durable_history"] = True
    else:
        now = datetime.now(timezone.utc)
        rows = [("integration", row.integration_id, row.model_dump(mode="json"))
                for row in control_plane.list_integrations() if not integration_id or row.integration_id == integration_id]
        rows += [("scope", row.scope_id, row.model_dump(mode="json"))
                 for row in control_plane.list_scopes(integration_id=integration_id)]
        from dsx_connect_v2.control_plane.coverage_inventory import asset_identity
        configured = {}
        for kind, key, row in rows:
            if kind == "scope":
                selector = row["resource_selector"].strip().strip("/")
                asset_id = asset_identity(row["integration_id"], row["resource_selector"])
                configured[asset_id] = {"integration_id": row["integration_id"], "selector": row["resource_selector"],
                    "normalized_selector": selector, "display_name": row["display_name"], "source": "configuration", "active": True}
        rows += [("asset", key, row) for key, row in configured.items()]
        events = [dict(event_id=i, entity_type=kind, entity_id=key, state=state,
                       occurred_at=now, operation="baseline") for i, (kind, key, state) in enumerate(rows)]
        data = coverage_history(events, now, days, now)
        data["durable_history"] = False
    data["scheduler_enabled"] = settings.scan_scheduler_enabled
    data["integration_id"] = integration_id
    return data


@router.get("/dashboard/coverage/snapshot")
def dashboard_coverage_snapshot(
    at: datetime,
    integration_id: str | None = None,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=1000),
    control_plane: ControlPlaneService = Depends(get_control_plane_service),
) -> dict:
    if at.tzinfo is None or at > datetime.now(timezone.utc):
        raise HTTPException(422, "Choose a recorded timestamp with an explicit timezone.")
    from dsx_connect_v2.control_plane.coverage import ProtectionCoverageStore
    db_url = getattr(control_plane.repo, "db_url", None)
    if not db_url:
        raise HTTPException(409, "Historical asset snapshots require persistent audit history.")
    try:
        return ProtectionCoverageStore(db_url).snapshot(at.astimezone(timezone.utc), integration_id,
                                                      offset=offset, limit=limit)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


class UIDiscoverySettingsUpdate(BaseModel):
    settings: "DiscoverySettings"
    expected_revision: int = Field(ge=1)


class UIDiscoveryRefreshRequest(BaseModel):
    integration_id: str | None = None


def _discovery_settings_store(control_plane):
    from dsx_connect_v2.control_plane.discovery_settings import DiscoverySettingsStore
    db_url = getattr(control_plane.repo, "db_url", None)
    if not db_url:
        raise HTTPException(409, "Discovery settings and queued refreshes require PostgreSQL.")
    return DiscoverySettingsStore(db_url)


@router.get("/settings/discovery")
def get_discovery_settings(control_plane: ControlPlaneService = Depends(get_control_plane_service)):
    if not getattr(control_plane.repo, "db_url", None):
        return {"available": False, "settings": DiscoverySettings().model_dump(), "revision": None,
                "inventory": [], "workers": [], "healthy_workers": 0}
    store = _discovery_settings_store(control_plane)
    return {"available": True, **store.settings(), **store.status()}


@router.put("/settings/discovery")
def update_discovery_settings(payload: UIDiscoverySettingsUpdate,
                              control_plane: ControlPlaneService = Depends(get_control_plane_service)):
    store = _discovery_settings_store(control_plane)
    try:
        return store.save_settings(payload.settings, payload.expected_revision)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/settings/discovery/refresh", status_code=202)
def request_discovery_refresh(payload: UIDiscoveryRefreshRequest,
                              control_plane: ControlPlaneService = Depends(get_control_plane_service)):
    store = _discovery_settings_store(control_plane)
    rows = control_plane.list_integrations()
    if payload.integration_id:
        row = control_plane.get_integration_or_404(payload.integration_id)
        if not row.enabled or not row.capability_discover:
            raise HTTPException(409, "Enable discovery on this connector before requesting a refresh.")
        rows = [row]
    eligible = [row.integration_id for row in rows if row.enabled and row.capability_discover]
    return {"status": "queued", "requests": store.request(eligible), "queued_connectors": len(eligible)}


class UIManagementSettingsUpdate(BaseModel):
    settings: ManagementSettings
    expected_revision: int = Field(ge=1)


def _management_store(control_plane):
    db_url = getattr(control_plane.repo, "db_url", None)
    if not db_url:
        raise HTTPException(409, "Management tasks require PostgreSQL.")
    return DailyAggregateStore(db_url)


@router.get("/settings/management")
def get_management_settings(control_plane: ControlPlaneService = Depends(get_control_plane_service)):
    if not getattr(control_plane.repo, "db_url", None):
        return {"available": False, "settings": ManagementSettings().model_dump(), "revision": None,
                "healthy_workers": 0, "workers": [], "task": None, "summary": {}, "pending_days": 0, "backfill": []}
    store = _management_store(control_plane)
    return {"available": True, **store.settings(), **store.status()}


@router.put("/settings/management")
def update_management_settings(payload: UIManagementSettingsUpdate,
                               control_plane: ControlPlaneService = Depends(get_control_plane_service)):
    try:
        return _management_store(control_plane).save_settings(payload.settings, payload.expected_revision)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/dashboard/daily-aggregates")
def get_daily_aggregates(days: int = Query(default=30, ge=1, le=365), integration_id: str | None = None,
                         offset: int = Query(default=0, ge=0), limit: int = Query(default=100, ge=1, le=1000),
                         control_plane: ControlPlaneService = Depends(get_control_plane_service)):
    now = datetime.now(timezone.utc)
    start = now.date() - timedelta(days=days-1)
    rows = _management_store(control_plane).history(start, now.date()+timedelta(days=1), integration_id, limit=limit+1, offset=offset)
    return {"timezone": "UTC", "start": start, "end": now, "offset": offset, "limit": limit,
            "has_more": len(rows)>limit, "aggregates": rows[:limit],
            "timing_semantics": "Exact daily timing statistics per connector; daily percentiles must not be averaged or combined into range percentiles.",
            "detail_retention_enabled": False}


@router.get("/dashboard/worker-time")
def dashboard_worker_time(
    days: int = Query(default=7),
    integration_id: str | None = None,
    job_service: JobService = Depends(get_job_service),
) -> dict:
    if days not in {1, 7, 30}:
        raise HTTPException(422, "days must be 1, 7, or 30")
    from dsx_connect_v2.jobs.dashboard import scan_worker_history
    return scan_worker_history(job_service.repo, days, integration_id=integration_id)


@router.get("/dashboard/dsxa-time")
def dashboard_dsxa_time(
    days: int = Query(default=7),
    integration_id: str | None = None,
    job_service: JobService = Depends(get_job_service),
) -> dict:
    if days not in {1, 7, 30}:
        raise HTTPException(422, "days must be 1, 7, or 30")
    from dsx_connect_v2.jobs.dashboard import scan_timing_history
    return scan_timing_history(job_service.repo, days, integration_id=integration_id, metric="dsxa")


@router.get("/dashboard/history")
def dashboard_scan_history(
    request: Request,
    days: int = Query(default=7),
    integration_id: str | None = None,
    job_service: JobService = Depends(get_job_service),
) -> dict:
    if days not in {1, 7, 30}:
        raise HTTPException(status_code=422, detail="days must be 1, 7, or 30")
    return request.app.state.dashboard_history_cache.get(job_service.repo, days, integration_id)

def _validate_scan_interval(start: datetime, end: datetime) -> None:
    if start.utcoffset() is None or end.utcoffset() is None or not timedelta(0) < end - start <= timedelta(days=1):
        raise HTTPException(status_code=422, detail="Use timezone-aware start/end spanning at most one day")


@router.get("/dashboard/scans")
def dashboard_scan_details(
    start: datetime, end: datetime,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=200),
    integration_id: str | None = None,
    job_service: JobService = Depends(get_job_service),
) -> dict:
    _validate_scan_interval(start, end)
    from dsx_connect_v2.jobs.dashboard import dashboard_scans
    return dashboard_scans(job_service.repo, start, end, offset, limit, integration_id)


_OPERATOR_CONSOLE_PATH = Path(__file__).resolve().parents[2] / "ui" / "operator_console.html"


class ConnectorHealthStatus(BaseModel):
    status: str = "unknown"
    endpoint: str | None = None
    checked_at: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class UIDsxaStatusResponse(BaseModel):
    state: str = "unknown"
    label: str = "DSXA unknown"
    mode: str = "stub"
    base_url: str | None = None
    endpoint: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class UIMetaResponse(BaseModel):
    product: str = "DSX-Connect"
    version: str
    display_name: str
    scanner_protected_entity: int | None = None


class UIIntegrationSummary(BaseModel):
    integration: IntegrationRecord
    scope_count: int = 0
    scopes: list[ProtectedScopeRecord] = Field(default_factory=list)
    connector_instance_count: int = 0
    connector_instances: list[ConnectorInstanceRecord] = Field(default_factory=list)
    reader_strategy: str | None = None
    proxy_base_url: str | None = None
    connector_name: str | None = None
    health: ConnectorHealthStatus = Field(default_factory=ConnectorHealthStatus)


class UIJobItemStageSummary(BaseModel):
    file_name: str | None = None
    job_item_id: str
    object_identity: str
    state: str
    scan: str
    policy: str
    remediation: str
    delivery: str
    dianna: str
    scan_reason: str | None = None
    policy_reason: str | None = None
    remediation_reason: str | None = None
    delivery_reason: str | None = None
    dianna_reason: str | None = None
    verdict: str | None = None
    file_hash: str | None = None
    file_type: str | None = None
    scan_result: dict[str, Any] = Field(default_factory=dict)
    failure_reason: str | None = None


class UIJobSummary(BaseModel):
    job: JobRecord
    item_summary: JobItemSummary
    latest_items: list[UIJobItemStageSummary] = Field(default_factory=list)
    failure_reason: str | None = None


class UIScanResultProgressSummary(BaseModel):
    total_items: int = 0
    terminal_items: int = 0
    percent_complete: float | None = None
    completed_items: int = 0
    failed_items: int = 0
    cancelled_items: int = 0


class UIScanResultFindingsSummary(BaseModel):
    clean: int = 0
    malicious: int = 0
    suspicious: int = 0
    not_scanned: int = 0
    unknown: int = 0
    failed: int = 0
    cancelled: int = 0
    sampled_items: int = 0
    sample_limit: int = 0


class UIScanResultRemediationSummary(BaseModel):
    pending: int = 0
    running: int = 0
    completed: int = 0
    failed: int = 0
    skipped: int = 0
    not_required: int = 0


class UIScanResultStatsSummary(BaseModel):
    total_bytes: int = 0
    measured_items: int = 0
    avg_bytes_per_file: float | None = None
    request_ms_count: int = 0
    read_ms_count: int = 0
    dsxa_ms_count: int = 0
    engine_ms_count: int = 0
    avg_file_size_bytes: float | None = None
    avg_request_ms: float | None = None
    avg_read_ms: float | None = None
    avg_dsxa_ms: float | None = None
    avg_engine_ms: float | None = None
    median_file_size_bytes: float | None = None
    median_engine_ms: float | None = None
    longest_scan_item: str | None = None
    longest_scan_ms: float | None = None
    job_elapsed_seconds: float | None = None
    files_per_second: float | None = None
    bytes_per_second: float | None = None
    request_bytes_per_second: float | None = None
    scan_bytes_per_second: float | None = None
    dsxa_bytes_per_second: float | None = None
    scan_ms_per_byte: float | None = None


class UIScanResultsStatsSummary(BaseModel):
    jobs: int = 0
    running_jobs: int = 0
    terminal_jobs: int = 0
    total_items: int = 0
    terminal_items: int = 0
    clean: int = 0
    malicious: int = 0
    suspicious: int = 0
    not_scanned: int = 0
    unknown: int = 0
    failed: int = 0
    cancelled: int = 0
    total_bytes: int = 0
    measured_items: int = 0
    avg_file_size_bytes: float | None = None
    avg_request_ms: float | None = None
    avg_read_ms: float | None = None
    avg_dsxa_ms: float | None = None
    avg_engine_ms: float | None = None
    median_file_size_bytes: float | None = None
    median_engine_ms: float | None = None


class UIScanResultTargetSummary(BaseModel):
    connector_name: str | None = None
    scope_name: str | None = None
    asset_name: str | None = None
    integration_id: str | None = None
    scope_id: str | None = None
    object_identity: str | None = None
    source: str | None = None
    source_label: str | None = None
    label: str | None = None


class UICancelSemantics(BaseModel):
    mode: str = "cooperative"
    message: str = "Cancel stops future work quickly; files already claimed into an in-memory scan batch may finish."
    immediate_file_level_cancel: bool = False


class UIScanResultSummary(BaseModel):
    job: JobRecord
    target: UIScanResultTargetSummary
    progress: UIScanResultProgressSummary
    findings: UIScanResultFindingsSummary
    remediation: UIScanResultRemediationSummary
    stats: UIScanResultStatsSummary = Field(default_factory=UIScanResultStatsSummary)
    started_at: str
    finished_at: str | None = None
    cancel: UICancelSemantics = Field(default_factory=UICancelSemantics)
    latest_items: list[UIJobItemStageSummary] = Field(default_factory=list)
    failure_reason: str | None = None


class UIScanResultsResponse(BaseModel):
    matching_jobs: int | None = None
    results: list[UIScanResultSummary] = Field(default_factory=list)
    stats: UIScanResultsStatsSummary = Field(default_factory=UIScanResultsStatsSummary)


class ScanResultCache:
    """Bound per-job summaries by both entry count and serialized size."""

    def __init__(self, max_entries: int = 256, max_bytes: int = 32 * 1024 * 1024) -> None:
        self._entries = OrderedDict()
        self._lock = Lock()
        self._max_entries = max_entries
        self._max_bytes = max_bytes
        self._size_bytes = 0

    def get(self, key, build) -> UIScanResultSummary:
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None:
                self._entries.move_to_end(key)
                return entry[0].model_copy(deep=True)
        result = build()
        size = len(result.model_dump_json().encode())
        if size > self._max_bytes:
            return result
        with self._lock:
            previous = self._entries.pop(key, None)
            if previous is not None:
                self._size_bytes -= previous[1]
            self._entries[key] = (result.model_copy(deep=True), size)
            self._size_bytes += size
            while len(self._entries) > self._max_entries or self._size_bytes > self._max_bytes:
                _, (_, removed_size) = self._entries.popitem(last=False)
                self._size_bytes -= removed_size
        return result


class UIOverview(BaseModel):
    scan_scheduler_enabled: bool = False
    integrations: list[UIIntegrationSummary] = Field(default_factory=list)
    scopes: list[ProtectedScopeRecord] = Field(default_factory=list)
    jobs: list[JobRecord] = Field(default_factory=list)
    job_summaries: list[UIJobSummary] = Field(default_factory=list)


class UIAssetsConnectorsResponse(BaseModel):
    connectors: list[UIIntegrationSummary] = Field(default_factory=list)


class UIScopeScanRequest(BaseModel):
    client_request_id: str | None = Field(default=None, max_length=64)
    issue_keys: list[str] = Field(default_factory=list, max_length=50)

    @field_validator("issue_keys")
    @classmethod
    def validate_issue_keys(cls, keys):
        normalized = list(dict.fromkeys(key.strip().upper() for key in keys))
        if any(not re.fullmatch(r"[A-Z][A-Z0-9_]*-[0-9]+", key) for key in normalized):
            raise ValueError("Enter Jira issue keys such as RD-28133")
        return normalized

    reader_strategy: str = "proxy"
    path: str | None = None
    limit: int = Field(default=10000, ge=1, le=100000)
    payload: dict[str, Any] = Field(default_factory=dict)


class UIProtectedScopeCreateRequest(BaseModel):
    scope_id: str | None = None
    integration_id: str = Field(min_length=1)
    scope_type: str = "path"
    resource_selector: str = Field(min_length=1)
    display_name: str = Field(min_length=1)
    mode: str = "full_scan"
    enabled: bool = True
    filter_expression: str | None = None
    post_scan_policy: dict[str, Any] = Field(default_factory=dict)

    def to_protected_scope_create(self) -> ProtectedScopeCreate:
        normalized_scope_type = self.scope_type.strip().lower().replace("-", "_")
        if normalized_scope_type != "identity":
            normalized_scope_type = "path"
        return ProtectedScopeCreate(
            scope_id=self.scope_id,
            integration_id=self.integration_id,
            scope_type=normalized_scope_type,
            resource_selector=self.resource_selector,
            display_name=self.display_name,
            mode="monitor" if self.mode == "monitor" else "full_scan",
            enabled=self.enabled,
            filter_expression=self.filter_expression,
            post_scan_policy=self.post_scan_policy,
        )


class UIAssetSummary(BaseModel):
    id: str
    display_name: str | None = None
    selector: str
    coverage_state: str = "unknown"
    matching_scope_id: str | None = None
    protected_subpaths: list[dict[str, Any]] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class UIAssetDiscoveryResponse(BaseModel):
    integration_id: str
    asset_type: str
    source: str = "configured_asset"
    status: str = "success"
    assets: list[UIAssetSummary] = Field(default_factory=list)
    next_cursor: str | None = None
    unsupported: bool = False
    message: str | None = None
    required_permission: str | None = None


class UIProtectedAssetSummary(BaseModel):
    integration_id: str
    integration_display_name: str
    platform: str
    asset_type: str
    id: str
    display_name: str | None = None
    selector: str
    coverage_state: str = "unknown"
    matching_scope_id: str | None = None
    protected_subpaths: list[dict[str, Any]] = Field(default_factory=list)
    scan_schedule: ScanSchedule | None = None
    monitoring_configured: bool = False
    monitoring_supported: bool = False
    policy: dict[str, Any] = Field(default_factory=dict)
    protected_entity: int | None = None
    inherited_protected_entity: int | None = None
    effective_protected_entity: int | None = None
    last_scan: dict[str, Any] | None = None
    findings: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)


class UIAssetsProtectedResponse(BaseModel):
    discovered_asset_count: int | None = None
    protected_asset_count: int | None = None
    assets: list[UIProtectedAssetSummary] = Field(default_factory=list)
    unsupported_integrations: list[str] = Field(default_factory=list)
    failed_integrations: list[dict[str, Any]] = Field(default_factory=list)
    next_cursors: dict[str, str | None] = Field(default_factory=dict)


class UIBulkAssetTarget(BaseModel):
    integration_id: str = Field(min_length=1)
    selector: str = Field(min_length=1)
    display_name: str | None = None


class UIBulkProtectionRequest(BaseModel):
    action: str = "apply"
    targets: list[UIBulkAssetTarget] = Field(default_factory=list, max_length=10000)
    all_matching: bool = False
    integration_ids: list[str] = Field(default_factory=list, max_length=1000)
    integration_id: str | None = None
    coverage_state: str | None = None
    asset_filter_value: str | None = None
    policy: dict[str, Any] = Field(default_factory=dict)
    replace_existing: bool = False


class UIPolicyAssignmentSummary(BaseModel):
    integration_id: str
    integration_display_name: str
    scope_id: str
    scope_display_name: str
    selector: str
    enabled: bool
    source: str = "scope"


class UIPolicySummary(BaseModel):
    policy_id: str
    display_name: str
    status: str = "active"
    definition: dict[str, Any] = Field(default_factory=dict)
    outcome_rules: dict[str, Any] = Field(default_factory=dict)
    assigned_assets: int = 0
    assignments: list[UIPolicyAssignmentSummary] = Field(default_factory=list)
    updated_at: str | None = None


class UIPoliciesResponse(BaseModel):
    policies: list[UIPolicySummary] = Field(default_factory=list)


class UISelectionTestRequest(BaseModel):
    model_config = {"extra": "forbid"}
    scope_id: str = Field(min_length=1)
    definition: dict[str, Any] = Field(default_factory=dict)


class UIScopePolicyUpdateRequest(BaseModel):
    policy: dict[str, Any] = Field(default_factory=dict)


class UIToggleEnabledRequest(BaseModel):
    enabled: bool


class UIScannerBindingUpdate(BaseModel):
    protected_entity: int | None = Field(default=None, ge=1)


class UIDemoSeedResponse(BaseModel):
    integrations: list[IntegrationRecord] = Field(default_factory=list)
    scopes: list[ProtectedScopeRecord] = Field(default_factory=list)
    jobs: list[UIJobSummary] = Field(default_factory=list)
    message: str = "demo_seed_applied"


def _failure_reason_from_item(item: JobItemRecord) -> str | None:
    error = item.error or item.scan_stage.error or item.policy_stage.error or item.remediation_stage.error or item.delivery_stage.error
    if not error:
        return None
    return str(error.get("reason") or error.get("code") or error.get("message") or "failed")


def _stage_reason(stage: Any) -> str | None:
    details = stage.error or stage.result or {}
    if not isinstance(details, dict):
        return None
    reason = details.get("reason") or details.get("code") or details.get("message")
    return str(reason) if reason else None


def _summarize_job_item(item: JobItemRecord) -> UIJobItemStageSummary:
    scan_result = item.scan_stage.result or {}
    file_info = scan_result.get("file_info") or scan_result.get("fileInfo") or {}
    return UIJobItemStageSummary(
        job_item_id=item.job_item_id,
        file_name=(item.payload.get("attribution") or {}).get("file_name"),
        object_identity=item.object_identity,
        state=item.state,
        scan=item.scan_stage.state,
        policy=item.policy_stage.state,
        remediation=item.remediation_stage.state,
        delivery=item.delivery_stage.state,
        dianna=item.dianna_stage.state,
        scan_reason=_stage_reason(item.scan_stage),
        policy_reason=_stage_reason(item.policy_stage),
        remediation_reason=_stage_reason(item.remediation_stage),
        delivery_reason=_stage_reason(item.delivery_stage),
        dianna_reason=_stage_reason(item.dianna_stage),
        verdict=scan_result.get("verdict"),
        file_hash=file_info.get("file_hash") or file_info.get("fileHash") or file_info.get("sha256"),
        file_type=file_info.get("file_type") or file_info.get("fileType"),
        scan_result=scan_result,
        failure_reason=_failure_reason_from_item(item),
    )


def _summarize_job(job_service: JobService, job: JobRecord) -> UIJobSummary:
    batch = job_service.get_batch_job_or_404(job.job_id)
    items = job_service.list_job_items(job_id=job.job_id, limit=5)
    failure_reason = None
    if job.error:
        failure_reason = str(job.error.get("reason") or job.error.get("code") or job.error.get("message") or "failed")
    if failure_reason is None:
        for item in items:
            failure_reason = _failure_reason_from_item(item)
            if failure_reason:
                break
    return UIJobSummary(
        job=job,
        item_summary=batch.item_summary,
        latest_items=[_summarize_job_item(item) for item in items],
        failure_reason=failure_reason,
    )


def _verdict_bucket(verdict: str | None) -> str:
    normalized = str(verdict or "").strip().lower()
    if normalized in {"benign", "clean", "allowed", "allow"}:
        return "clean"
    if normalized in {"malicious", "malware", "infected", "non-compliant", "non_compliant"}:
        return "malicious"
    if normalized in {"suspicious"}:
        return "suspicious"
    if normalized in {"not scanned", "not_scanned", "notscanned"}:
        return "not_scanned"
    return "unknown"


def _summarize_findings(items: list[JobItemRecord], *, sample_limit: int) -> UIScanResultFindingsSummary:
    findings = UIScanResultFindingsSummary(sampled_items=len(items), sample_limit=sample_limit)
    for item in items:
        if item.state == "failed":
            findings.failed += 1
            continue
        if item.state == "cancelled":
            findings.cancelled += 1
            continue
        if item.scan_stage.state != "completed":
            findings.unknown += 1
            continue
        bucket = _verdict_bucket((item.scan_stage.result or {}).get("verdict"))
        if bucket == "clean":
            findings.clean += 1
        elif bucket == "malicious":
            findings.malicious += 1
        elif bucket == "suspicious":
            findings.suspicious += 1
        elif bucket == "not_scanned":
            findings.not_scanned += 1
        else:
            findings.unknown += 1
    return findings


def _summarize_remediation(items: list[JobItemRecord]) -> UIScanResultRemediationSummary:
    summary = UIScanResultRemediationSummary()
    for item in items:
        state = item.remediation_stage.state
        if state == "pending":
            if item.scan_stage.state in {"pending", "running"} or item.state in {"accepted", "publish_pending", "queued", "scanning"}:
                summary.not_required += 1
            else:
                summary.pending += 1
        elif state == "running":
            summary.running += 1
        elif state == "completed":
            summary.completed += 1
        elif state == "failed":
            summary.failed += 1
        elif state == "skipped":
            summary.skipped += 1
    return summary


def _first_number(*values: Any) -> float | None:
    for value in values:
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                continue
            try:
                return float(stripped)
            except ValueError:
                continue
    return None


def _nested_get(data: dict[str, Any], path: tuple[str, ...]) -> Any:
    current: Any = data
    for key in path:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _item_size_bytes(item: JobItemRecord) -> int | None:
    metadata = item.scan_stage.metadata or {}
    scan_result = item.scan_stage.result or {}
    file_info = scan_result.get("file_info") or scan_result.get("fileInfo") or {}
    value = _first_number(
        metadata.get("contentLength"),
        metadata.get("content_length"),
        item.payload.get("sizeInBytes"),
        item.payload.get("size_in_bytes"),
        item.payload.get("contentLength"),
        item.payload.get("content_length"),
        file_info.get("file_size_in_bytes"),
        file_info.get("fileSizeInBytes"),
        file_info.get("sizeInBytes"),
        file_info.get("size"),
    )
    return int(value) if value is not None and value >= 0 else None


def _item_engine_ms(item: JobItemRecord) -> float | None:
    metadata = item.scan_stage.metadata or {}
    scan_result = item.scan_stage.result or {}
    scan_duration_us = _first_number(
        scan_result.get("scan_duration_in_microseconds"),
        scan_result.get("scanDurationUs"),
        _nested_get(scan_result, ("details", "scanDurationUs")),
    )
    if scan_duration_us is not None:
        return round(scan_duration_us / 1000.0, 3)
    return _first_number(metadata.get("scannerEngineElapsedMs"))


def _item_request_ms(item: JobItemRecord) -> float | None:
    metadata = item.scan_stage.metadata or {}
    return _first_number(metadata.get("requestElapsedMs"))


def _item_read_ms(item: JobItemRecord) -> float | None:
    metadata = item.scan_stage.metadata or {}
    return _first_number(metadata.get("readElapsedMs"), metadata.get("readerElapsedMs"), metadata.get("streamReadElapsedMs"))


def _item_dsxa_ms(item: JobItemRecord) -> float | None:
    metadata = item.scan_stage.metadata or {}
    return _first_number(metadata.get("dsxaElapsedMs"))


def _avg(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 3) if values else None


def _median(values: list[float]) -> float | None:
    return round(statistics.median(values), 3) if values else None


def _duration_seconds(started: Any, finished: Any) -> float | None:
    if started is None:
        return None
    end = finished or utcnow()
    return round(max(0.0, (end - started).total_seconds()), 3)


def _summarize_scan_stats(job: JobRecord, items: list[JobItemRecord], *, terminal_items: int) -> UIScanResultStatsSummary:
    sizes: list[float] = []
    request_ms: list[float] = []
    read_ms: list[float] = []
    dsxa_ms: list[float] = []
    engine_ms: list[float] = []
    longest_item: str | None = None
    longest_ms: float | None = None
    for item in items:
        size = _item_size_bytes(item)
        if size is not None:
            sizes.append(float(size))
        request = _item_request_ms(item)
        if request is not None:
            request_ms.append(request)
        read = _item_read_ms(item)
        if read is not None:
            read_ms.append(read)
        dsxa = _item_dsxa_ms(item)
        if dsxa is not None:
            dsxa_ms.append(dsxa)
        engine = _item_engine_ms(item)
        if engine is not None:
            engine_ms.append(engine)
            if longest_ms is None or engine > longest_ms:
                longest_ms = engine
                longest_item = item.object_identity

    total_bytes = int(sum(sizes))
    elapsed_seconds = _duration_seconds(job.created_at, job.completed_at)
    bytes_per_second = round(total_bytes / elapsed_seconds, 3) if total_bytes and elapsed_seconds else None
    request_total_seconds = sum(request_ms) / 1000.0
    request_bytes_per_second = round(total_bytes / request_total_seconds, 3) if total_bytes and request_total_seconds else None
    files_per_second = round(terminal_items / elapsed_seconds, 3) if terminal_items and elapsed_seconds else None
    dsxa_total_seconds = sum(dsxa_ms) / 1000.0
    dsxa_bytes_per_second = round(total_bytes / dsxa_total_seconds, 3) if total_bytes and dsxa_total_seconds else None
    engine_total_seconds = sum(engine_ms) / 1000.0
    scan_bytes_per_second = round(total_bytes / engine_total_seconds, 3) if total_bytes and engine_total_seconds else None
    return UIScanResultStatsSummary(
        total_bytes=total_bytes,
        measured_items=len(sizes),
        avg_bytes_per_file=_avg(sizes),
        request_ms_count=len(request_ms),
        read_ms_count=len(read_ms),
        dsxa_ms_count=len(dsxa_ms),
        engine_ms_count=len(engine_ms),
        avg_file_size_bytes=_avg(sizes),
        avg_request_ms=_avg(request_ms),
        avg_read_ms=_avg(read_ms),
        avg_dsxa_ms=_avg(dsxa_ms),
        avg_engine_ms=_avg(engine_ms),
        median_file_size_bytes=_median(sizes),
        median_engine_ms=_median(engine_ms),
        longest_scan_item=longest_item,
        longest_scan_ms=round(longest_ms, 3) if longest_ms is not None else None,
        job_elapsed_seconds=elapsed_seconds,
        files_per_second=files_per_second,
        bytes_per_second=bytes_per_second,
        request_bytes_per_second=request_bytes_per_second,
        scan_bytes_per_second=scan_bytes_per_second,
        dsxa_bytes_per_second=dsxa_bytes_per_second,
        scan_ms_per_byte=round((sum(engine_ms) / total_bytes), 6) if total_bytes and engine_ms else None,
    )


def _summarize_scan_results_stats(results: list[UIScanResultSummary]) -> UIScanResultsStatsSummary:
    request_ms: list[float] = []
    read_ms: list[float] = []
    dsxa_ms: list[float] = []
    engine_ms: list[float] = []
    summary = UIScanResultsStatsSummary(jobs=len(results))
    for result in results:
        if result.job.state in {"completed", "failed", "cancelled"}:
            summary.terminal_jobs += 1
        else:
            summary.running_jobs += 1
        summary.total_items += result.progress.total_items
        summary.terminal_items += result.progress.terminal_items
        summary.clean += result.findings.clean
        summary.malicious += result.findings.malicious
        summary.suspicious += result.findings.suspicious
        summary.not_scanned += result.findings.not_scanned
        summary.unknown += result.findings.unknown
        summary.failed += result.findings.failed
        summary.cancelled += result.findings.cancelled
        summary.total_bytes += result.stats.total_bytes
        summary.measured_items += result.stats.measured_items
        if result.stats.avg_request_ms is not None and result.stats.request_ms_count:
            request_ms.extend([result.stats.avg_request_ms] * result.stats.request_ms_count)
        if result.stats.avg_read_ms is not None and result.stats.read_ms_count:
            read_ms.extend([result.stats.avg_read_ms] * result.stats.read_ms_count)
        if result.stats.avg_dsxa_ms is not None and result.stats.dsxa_ms_count:
            dsxa_ms.extend([result.stats.avg_dsxa_ms] * result.stats.dsxa_ms_count)
        if result.stats.avg_engine_ms is not None and result.stats.engine_ms_count:
            engine_ms.extend([result.stats.avg_engine_ms] * result.stats.engine_ms_count)
    summary.avg_file_size_bytes = (
        round(summary.total_bytes / summary.measured_items, 3) if summary.measured_items else None
    )
    summary.avg_request_ms = _avg(request_ms)
    summary.avg_read_ms = _avg(read_ms)
    summary.avg_dsxa_ms = _avg(dsxa_ms)
    summary.avg_engine_ms = _avg(engine_ms)
    return summary


def _scan_sample_items(items: list[JobItemRecord], *, limit: int = 10) -> list[JobItemRecord]:
    def priority(item: JobItemRecord) -> tuple[int, int]:
        if item.scan_stage.state == "completed":
            return (0, item.item_index)
        if item.state in {"accepted", "publish_pending", "queued", "scanning"} or item.scan_stage.state in {"pending", "running"}:
            return (1, item.item_index)
        return (2, item.item_index)

    return sorted(items, key=priority)[:limit]


def _scan_source_label(source: Any) -> str | None:
    raw = str(source or "").strip()
    if not raw:
        return None
    labels = {
        "connector": "Connector request",
        "connector_monitor": "Monitor event",
        "desktop_transfer": "Application submission",
        "file_gateway_api": "Application submission",
        "ui_scope_scan": "Manual scan",
    }
    return labels.get(raw, raw.replace("_", " ").title())


def _scan_result_target(job: JobRecord) -> UIScanResultTargetSummary:
    payload = job.payload or {}
    source = payload.get("source")
    label = (
        payload.get("scopeSelector")
        or payload.get("selector")
        or payload.get("path")
        or job.object_identity
        or job.scope_id
        or job.integration_id
    )
    return UIScanResultTargetSummary(
        integration_id=job.integration_id,
        scope_id=job.scope_id,
        object_identity=job.object_identity,
        source=source,
        source_label=_scan_source_label(source),
        label=str(label) if label is not None else None,
    )


def _summarize_scan_result(
    job_service: JobService,
    job: JobRecord,
    *,
    item_limit: int,
    stats_item_limit: int = 1000,
) -> UIScanResultSummary:
    progress = job_service.get_job_progress(job.job_id, item_limit=item_limit)
    items = job_service.list_job_items(job_id=job.job_id, limit=max(item_limit, stats_item_limit))
    failure_reason = None
    if job.error:
        failure_reason = str(job.error.get("reason") or job.error.get("code") or job.error.get("message") or "failed")
    if failure_reason is None:
        for item in items:
            failure_reason = _failure_reason_from_item(item)
            if failure_reason:
                break
    return UIScanResultSummary(
        job=job,
        target=_scan_result_target(job),
        progress=UIScanResultProgressSummary(
            total_items=progress.total_items,
            terminal_items=progress.terminal_items,
            percent_complete=progress.percent_complete,
            completed_items=progress.item_summary.completed,
            failed_items=progress.item_summary.failed,
            cancelled_items=progress.item_summary.cancelled,
        ),
        findings=_summarize_findings(items, sample_limit=item_limit),
        remediation=_summarize_remediation(items),
        stats=_summarize_scan_stats(job, items, terminal_items=progress.terminal_items),
        started_at=job.created_at.isoformat(),
        finished_at=job.completed_at.isoformat() if job.completed_at is not None else None,
        latest_items=[_summarize_job_item(item) for item in _scan_sample_items(items, limit=10)],
        failure_reason=failure_reason,
    )


def _load_operator_console_html() -> str:
    return _OPERATOR_CONSOLE_PATH.read_text(encoding="utf-8")




def _build_connector_health_url(base_url: str | None, connector_name: str | None) -> str | None:
    if not base_url:
        return None
    normalized = base_url.rstrip("/") + "/"
    if connector_name:
        return urllib_parse.urljoin(normalized, f"{connector_name.strip('/')}/healthz")
    return urllib_parse.urljoin(normalized, "healthz")


def _build_connector_repo_check_url(base_url: str | None, connector_name: str | None, *, preview_limit: int) -> str | None:
    if not base_url:
        return None
    normalized = base_url.rstrip("/") + "/"
    path = f"{connector_name.strip('/')}/repo_check" if connector_name else "repo_check"
    endpoint = urllib_parse.urljoin(normalized, path)
    return f"{endpoint}?{urllib_parse.urlencode({'preview': str(preview_limit)})}"


def _build_connector_objects_url(
    base_url: str | None,
    connector_name: str | None,
    *,
    scope: str,
    limit: int,
    cursor: str | None,
) -> str | None:
    if not base_url:
        return None
    normalized = base_url.rstrip("/") + "/"
    path = f"{connector_name.strip('/')}/objects" if connector_name else "objects"
    endpoint = urllib_parse.urljoin(normalized, path)
    query = {"scope": scope, "limit": str(limit)}
    if cursor:
        query["cursor"] = cursor
    return f"{endpoint}?{urllib_parse.urlencode(query)}"


def _fetch_connector_objects_page(
    base_url: str | None,
    connector_name: str | None,
    *,
    scope: str,
    limit: int,
    cursor: str | None,
    protection_policy: dict | None = None,
    timeout_seconds: float = 30.0,
) -> dict[str, Any] | None:
    endpoint = _build_connector_objects_url(
        base_url,
        connector_name,
        scope=scope,
        limit=limit,
        cursor=cursor,
    )
    if endpoint is None:
        if protection_policy is not None:
            raise HTTPException(502, "filtered_enumeration_unavailable")
        return None
    if protection_policy is None:
        request = urllib_request.Request(endpoint, method="GET", headers={"Accept": "application/json"})
    else:
        request = urllib_request.Request(endpoint.split("?", 1)[0] + "/query", method="POST",
            data=json.dumps({"scope": scope, "limit": limit, "cursor": cursor,
                             "protection_policy": protection_policy}).encode(),
            headers={"Accept": "application/json", "Content-Type": "application/json"})
    try:
        with urllib_request.urlopen(request, timeout=timeout_seconds) as response:
            body = response.read().decode("utf-8") or "{}"
    except urllib_error.HTTPError as exc:
        if protection_policy is None and exc.code == 404:
            return None
        raise HTTPException(status_code=502, detail={"code": "connector_object_listing_http_error", "status_code": exc.code}) from exc
    except (urllib_error.URLError, TimeoutError) as exc:
        if protection_policy is not None:
            raise HTTPException(502, "filtered_enumeration_unavailable") from exc
        return None
    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        if protection_policy is not None:
            raise HTTPException(502, "invalid_filtered_enumeration_response") from exc
        return None
    if protection_policy is not None and (not isinstance(payload, dict) or not payload.get("selection_applied")):
        raise HTTPException(502, "connector_did_not_apply_selection")
    return payload if isinstance(payload, dict) else None


def _connector_selection_policy(scope, integration, instances):
    """Only push down when every live service replica advertises support."""
    live = [row for row in instances if row.expires_at > utcnow()]
    if not live or not all(row.capabilities.get("enumeration_filter") and (row.labels.get("selection") or {}).get("format") == "rsync-filter-v3" for row in live):
        return None
    from dsx_connect_v2.control_plane.config_models import resolve_policy_runtime_config
    policy = resolve_policy_runtime_config(integration.config, scope.post_scan_policy)
    return policy.model_dump(mode="json", exclude_none=True, include={
        "protection_filter", "malicious_verdict", "non_compliance", "not_scanned", "remediation_plan_by_verdict"})


def _protection_listing_predicate(scope, integration):
    from shared.protection.filters import ProtectionFilter, relative_path
    from dsx_connect_v2.control_plane.config_models import resolve_policy_runtime_config
    policy = resolve_policy_runtime_config(integration.config, scope.post_scan_policy)
    selection = ProtectionFilter(policy.model_dump(mode="json", exclude_none=True))
    def accept(item):
        metadata = item.get("metadata") or {}
        data = {"path": item.get("location"), "metainfo": item.get("display_name")}
        if metadata.get("issue_key") and metadata.get("filename"):
            data["protectionPath"] = metadata["issue_key"] + "/" + metadata["filename"]
        try:
            path = relative_path(scope.resource_selector, item.get("identity") or "", data, platform=integration.platform)
        except ValueError as exc:
            if selection.has_rules:
                raise HTTPException(422, {"code": str(exc)}) from exc
            path = str(item.get("display_name") or item.get("location") or "").strip("/")
        return selection.allows(path, repository_path=item.get("identity"))
    return accept, selection


def _fetch_connector_object_listing(
    base_url: str | None,
    connector_name: str | None,
    *,
    scope: str,
    max_items: int,
    accept=None,
    protection_policy: dict | None = None,
    on_page=None,
    should_stop=None,
) -> tuple[list[dict[str, Any]], bool, int]:
    objects: list[dict[str, Any]] = []
    cursor: str | None = None
    pages = 0
    supported = False
    seen_cursors = set()
    while len(objects) < max_items:
        if should_stop and should_stop():
            raise HTTPException(409, "scan_preparation_cancelled")
        if cursor in seen_cursors:
            raise HTTPException(502, "connector_cursor_did_not_advance")
        seen_cursors.add(cursor)
        page_limit = min(1000, max_items - len(objects))
        payload = _fetch_connector_objects_page(
            base_url,
            connector_name,
            scope=scope,
            limit=page_limit,
            cursor=cursor,
            **({"protection_policy": protection_policy} if protection_policy is not None else {}),
        )
        if payload is None:
            if protection_policy is not None:
                raise HTTPException(502, "filtered_enumeration_unavailable")
            return objects, supported, pages
        supported = not bool(payload.get("unsupported"))
        if not supported:
            if protection_policy is not None:
                raise HTTPException(502, "filtered_enumeration_not_supported")
            return objects, supported, pages
        if str(payload.get("status") or "success").lower() != "success":
            if protection_policy is not None:
                raise HTTPException(502, "filtered_enumeration_failed")
            return objects, False, pages
        pages += 1
        for raw in payload.get("objects") or []:
            if isinstance(raw, dict):
                identity = str(raw.get("identity") or "").strip()
                if identity and (accept is None or accept(raw)):
                    objects.append(raw)
                    if len(objects) >= max_items:
                        break
        if on_page:
            on_page(pages, len(objects))
        cursor = payload.get("next_cursor") or payload.get("nextCursor")
        if not cursor:
            break
    return objects, supported, pages


def _fetch_connector_preview(base_url: str | None, connector_name: str | None, *, limit: int) -> list[str]:
    endpoint = _build_connector_repo_check_url(base_url, connector_name, preview_limit=limit)
    if endpoint is None:
        return []
    request = urllib_request.Request(endpoint, method="GET", headers={"Accept": "application/json"})
    try:
        with urllib_request.urlopen(request, timeout=30.0) as response:
            body = response.read().decode("utf-8") or "{}"
    except urllib_error.HTTPError:
        return []
    except urllib_error.URLError:
        return []
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        return []
    preview = payload.get("preview") if isinstance(payload, dict) else None
    if not isinstance(preview, list):
        return []
    return [item.strip() for item in preview if isinstance(item, str) and item.strip()][:limit]


def _scope_relative_object_path(scope_selector: str, object_identity: str) -> str:
    selector = scope_selector.strip().strip("/")
    identity = object_identity.strip()
    if selector and identity == selector:
        return ""
    prefix = selector + "/"
    if selector and identity.startswith(prefix):
        return identity[len(prefix):]
    return identity




def _probe_connector_health(base_url: str | None, connector_name: str | None) -> ConnectorHealthStatus:
    endpoint = _build_connector_health_url(base_url, connector_name)
    if endpoint is None:
        return ConnectorHealthStatus(
            status="unknown",
            endpoint=None,
            details={"reason": "connector_endpoint_not_configured"},
        )
    request = urllib_request.Request(endpoint, method="GET")
    try:
        with urllib_request.urlopen(request, timeout=2.0) as response:
            body = response.read().decode("utf-8") or "{}"
            parsed = json.loads(body)
            return ConnectorHealthStatus(
                status="healthy",
                endpoint=endpoint,
                checked_at=None,
                details=parsed if isinstance(parsed, dict) else {"raw": parsed},
            )
    except urllib_error.HTTPError as exc:
        return ConnectorHealthStatus(
            status="unhealthy",
            endpoint=endpoint,
            details={
                "reason": "http_error",
                "status_code": exc.code,
            },
        )
    except (urllib_error.URLError, TimeoutError) as exc:
        return ConnectorHealthStatus(
            status="unhealthy",
            endpoint=endpoint,
            details={
                "reason": "transport_error",
                "message": str(exc),
            },
        )
    except json.JSONDecodeError:
        return ConnectorHealthStatus(
            status="healthy",
            endpoint=endpoint,
            details={"reason": "non_json_health_response"},
        )


def _effective_scanner_mode() -> str:
    mode = settings.scanner.mode
    if mode == "auto":
        return "dsxa" if settings.scanner.base_url.strip() else "stub"
    return mode


def _build_dsxa_probe_url(base_url: str | None) -> str | None:
    if not base_url:
        return None
    return base_url.rstrip("/") + "/"


def _probe_dsxa_endpoint(
    *,
    endpoint: str,
    base_url: str,
    mode: str,
    headers: dict[str, str],
    timeout: float,
    verify_tls: bool,
) -> UIDsxaStatusResponse:
    request = urllib_request.Request(endpoint, method="GET", headers=headers)
    context = None
    if endpoint.startswith("https://") and not verify_tls:
        context = ssl._create_unverified_context()
    try:
        if context is not None:
            with urllib_request.urlopen(request, timeout=timeout, context=context) as response:
                return UIDsxaStatusResponse(
                    state="active",
                    label="DSXA active",
                    mode=mode,
                    base_url=base_url,
                    endpoint=endpoint,
                    details={"effective_mode": _effective_scanner_mode(), "status_code": response.status},
                )
        with urllib_request.urlopen(request, timeout=timeout) as response:
            return UIDsxaStatusResponse(
                state="active",
                label="DSXA active",
                mode=mode,
                base_url=base_url,
                endpoint=endpoint,
                details={"effective_mode": _effective_scanner_mode(), "status_code": response.status},
            )
    except urllib_error.HTTPError as exc:
        return UIDsxaStatusResponse(
            state="active",
            label="DSXA reachable",
            mode=mode,
            base_url=base_url,
            endpoint=endpoint,
            details={"effective_mode": _effective_scanner_mode(), "reason": "http_response", "status_code": exc.code},
        )
    except (urllib_error.URLError, TimeoutError, OSError, ValueError) as exc:
        return UIDsxaStatusResponse(
            state="unreachable",
            label="DSXA can't reach",
            mode=mode,
            base_url=base_url,
            endpoint=endpoint,
            details={"effective_mode": _effective_scanner_mode(), "reason": "transport_error", "message": str(exc)},
        )


def _probe_dsxa_status() -> UIDsxaStatusResponse:
    mode = _effective_scanner_mode()
    base_url = settings.scanner.base_url.strip()
    if mode == "stub":
        return UIDsxaStatusResponse(
            state="stub",
            label="DSXA stub",
            mode=settings.scanner.mode,
            base_url=base_url or None,
            details={"effective_mode": mode},
        )
    endpoint = _build_dsxa_probe_url(base_url)
    if endpoint is None:
        return UIDsxaStatusResponse(
            state="not_configured",
            label="DSXA not configured",
            mode=settings.scanner.mode,
            base_url=None,
            details={"effective_mode": mode, "reason": "scanner_base_url_not_configured"},
        )
    headers = {"Accept": "application/json"}
    if settings.scanner.dsxa_auth_token:
        headers["Authorization"] = f"Bearer {settings.scanner.dsxa_auth_token}"
    timeout = min(max(float(settings.scanner.timeout_seconds or 2.0), 0.1), 2.0)
    result = _probe_dsxa_endpoint(
        endpoint=endpoint,
        base_url=base_url,
        mode=settings.scanner.mode,
        headers=headers,
        timeout=timeout,
        verify_tls=settings.scanner.verify_tls,
    )
    if result.state == "unreachable" and endpoint.startswith("https://"):
        fallback_endpoint = "http://" + endpoint.removeprefix("https://")
        fallback = _probe_dsxa_endpoint(
            endpoint=fallback_endpoint,
            base_url=base_url,
            mode=settings.scanner.mode,
            headers=headers,
            timeout=min(timeout, 1.0),
            verify_tls=True,
        )
        if fallback.state == "active":
            fallback.state = "scheme_mismatch"
            fallback.label = "DSXA use HTTP"
            fallback.details["configured_endpoint"] = endpoint
            fallback.details["https_error"] = result.details.get("message")
            fallback.details["reason"] = "https_failed_http_reachable"
            return fallback
    return result


def _summarize_integration(
    integration: IntegrationRecord,
    *,
    scopes: list[ProtectedScopeRecord],
    connector_instances: list[ConnectorInstanceRecord],
) -> UIIntegrationSummary:
    runtime = parse_integration_runtime_config(integration.config)
    reader_strategy = runtime.reader.default_strategy if runtime.reader is not None else runtime.reader_strategy
    proxy = runtime.reader.proxy if runtime.reader is not None else None
    health = _connector_instance_health(connector_instances)
    if health is None:
        health = _probe_connector_health(
            proxy.base_url if proxy is not None else None,
            proxy.connector_name if proxy is not None else None,
        )
    return UIIntegrationSummary(
        integration=integration,
        scope_count=len(scopes),
        scopes=scopes,
        connector_instance_count=len(connector_instances),
        connector_instances=connector_instances,
        reader_strategy=reader_strategy,
        proxy_base_url=proxy.base_url if proxy is not None else None,
        connector_name=proxy.connector_name if proxy is not None else None,
        health=health,
    )


def _connector_instance_health(connector_instances: list[ConnectorInstanceRecord]) -> ConnectorHealthStatus | None:
    if not connector_instances:
        return None
    now = utcnow()
    live_instances = [instance for instance in connector_instances if instance.expires_at > now]
    if not live_instances:
        latest = max(connector_instances, key=lambda instance: instance.last_seen_at)
        return ConnectorHealthStatus(
            status="stale",
            endpoint=latest.base_url,
            checked_at=latest.last_seen_at.isoformat(),
            details={
                "connector_instance_id": latest.connector_instance_id,
                "last_health": latest.health,
                "expires_at": latest.expires_at.isoformat(),
            },
        )
    priority = {"healthy": 0, "degraded": 1, "unknown": 2, "unhealthy": 3}
    best = sorted(live_instances, key=lambda instance: priority.get(instance.health, 99))[0]
    return ConnectorHealthStatus(
        status=best.health,
        endpoint=best.base_url,
        checked_at=best.last_seen_at.isoformat(),
        details={
            "connector_instance_id": best.connector_instance_id,
            "live_instances": len(live_instances),
            "registered_instances": len(connector_instances),
        },
    )




def _list_ui_integration_summaries(service: ControlPlaneService) -> list[UIIntegrationSummary]:
    integrations = service.list_integrations()
    scopes = service.list_scopes()
    connector_instances = service.list_connector_instances()
    scopes_by_integration: dict[str, list[ProtectedScopeRecord]] = {}
    for scope in scopes:
        scopes_by_integration.setdefault(scope.integration_id, []).append(scope)
    connector_instances_by_integration: dict[str, list[ConnectorInstanceRecord]] = {}
    for connector_instance in connector_instances:
        connector_instances_by_integration.setdefault(connector_instance.integration_id, []).append(connector_instance)
    return [
        _summarize_integration(
            integration,
            scopes=scopes_by_integration.get(integration.integration_id, []),
            connector_instances=connector_instances_by_integration.get(integration.integration_id, []),
        )
        for integration in integrations
    ]


def _get_or_create_integration(service: ControlPlaneService, payload: IntegrationCreate) -> IntegrationRecord:
    for existing in service.list_integrations():
        if payload.integration_id and existing.integration_id == payload.integration_id:
            return existing
        if existing.platform == payload.platform and existing.platform_key == payload.platform_key:
            return existing
    return service.create_integration(payload)


def _get_or_create_scope(service: ControlPlaneService, payload: ProtectedScopeCreate) -> ProtectedScopeRecord:
    for existing in service.list_scopes(integration_id=payload.integration_id):
        if payload.scope_id and existing.scope_id == payload.scope_id:
            return existing
        if existing.scope_type == payload.scope_type and existing.resource_selector == payload.resource_selector:
            return existing
    return service.create_scope(payload)


def _is_demo_seed_allowed() -> bool:
    return settings.environment.strip().lower() in {"dev", "local", "test"}


async def _seed_demo_data(control_plane: ControlPlaneService, job_service: JobService) -> UIDemoSeedResponse:
    if not _is_demo_seed_allowed():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "demo_seed_disabled",
                "message": "Demo seed data is only available in dev, local, or test environments.",
            },
        )

    gcs = _get_or_create_integration(
        control_plane,
        IntegrationCreate(
            integration_id="demo-gcs",
            platform="gcs",
            platform_key="demo-gcp-project",
            display_name="Demo GCS Connector",
            capability_discover=True,
            capability_monitor=True,
            capability_enumerate=True,
            capability_read=True,
            capability_remediate=True,
            config={
                "reader": {
                    "default_strategy": "proxy",
                    "proxy": {
                        "base_url": "http://127.0.0.1:8630",
                        "connector_name": "google-cloud-storage-connector",
                        "auth_mode": "none",
                    },
                },
                "policy": {
                    "policy_id": "demo-detect-only",
                    "malicious_verdict": {"action": "detect_only"},
                },
                "remediation": {
                    "supports_move": True,
                    "supports_tag": True,
                    "supports_movetag": True,
                },
            },
        ),
    )
    fs = _get_or_create_integration(
        control_plane,
        IntegrationCreate(
            integration_id="demo-filesystem",
            platform="filesystem",
            platform_key="demo-local",
            display_name="Demo Filesystem Connector",
            capability_discover=True,
            capability_monitor=True,
            capability_enumerate=True,
            capability_read=True,
            capability_remediate=True,
            config={
                "reader": {
                    "default_strategy": "proxy",
                    "proxy": {
                        "base_url": "http://127.0.0.1:8620",
                        "connector_name": "filesystem-connector",
                        "auth_mode": "none",
                    },
                },
                "remediation": {
                    "supports_move": True,
                    "supports_delete": True,
                },
            },
        ),
    )

    gcs_scope = _get_or_create_scope(
        control_plane,
        ProtectedScopeCreate(
            scope_id="demo-scope-gcs-finance",
            integration_id=gcs.integration_id,
            scope_type="path",
            resource_selector="demo-finance-bucket/incoming",
            display_name="Finance Incoming",
            mode="full_scan",
            post_scan_policy={
                "policy_id": "demo-quarantine-malware",
                "malicious_verdict": {"action": "quarantine", "tag_on_quarantine": True},
                "auto_dianna_on_verdicts": ["malicious"],
            },
        ),
    )
    fs_scope = _get_or_create_scope(
        control_plane,
        ProtectedScopeCreate(
            scope_id="demo-scope-fs-legal",
            integration_id=fs.integration_id,
            scope_type="path",
            resource_selector="/demo/legal-review",
            display_name="Legal Review Share",
            mode="full_scan",
            post_scan_policy={
                "policy_id": "demo-detect-only",
                "malicious_verdict": {"action": "detect_only"},
            },
        ),
    )

    gcs_batch = await job_service.submit_batch_job(
        BatchJobSubmitRequest(
            job_id="demo-job-gcs-scan",
            integration_id=gcs.integration_id,
            scope_id=gcs_scope.scope_id,
            idempotency_key="demo-seed-gcs-scan",
            payload={"source": "demo_seed", "scopeSelector": gcs_scope.resource_selector, "enumerationMode": "sample"},
            items=[
                {"object_identity": "demo-finance-bucket/incoming/vendor-invoice.pdf", "payload": {"readerStrategy": "proxy"}},
                {"object_identity": "demo-finance-bucket/incoming/payroll-export.csv", "payload": {"readerStrategy": "proxy"}},
                {"object_identity": "demo-finance-bucket/incoming/eicar-sample.txt", "payload": {"readerStrategy": "proxy"}},
            ],
        )
    )
    gcs_items = job_service.list_job_items(job_id=gcs_batch.job.job_id, limit=10)
    if gcs_items and gcs_items[0].scan_stage.state != "completed":
        job_service.complete_scan_only(
            gcs_items[0].job_item_id,
            StageUpdateRequest(state="completed", result={"verdict": "Benign", "scanGuid": "demo-clean"}),
        )
    if len(gcs_items) > 1 and gcs_items[1].scan_stage.state != "completed":
        job_service.complete_scan_only(
            gcs_items[1].job_item_id,
            StageUpdateRequest(state="completed", result={"verdict": "Suspicious", "scanGuid": "demo-suspicious"}),
        )
    if len(gcs_items) > 2 and gcs_items[2].scan_stage.state != "completed":
        job_service.complete_scan_only(
            gcs_items[2].job_item_id,
            StageUpdateRequest(state="completed", result={"verdict": "Malicious", "scanGuid": "demo-malicious"}),
        )
    if len(gcs_items) > 2 and gcs_items[2].remediation_stage.state != "completed":
        job_service.update_remediation_stage(
            gcs_items[2].job_item_id,
            StageUpdateRequest(
                state="completed",
                result={"action": "quarantine", "outcome": "success", "targetPath": "demo-quarantine"},
            ),
        )

    fs_batch = await job_service.submit_batch_job(
        BatchJobSubmitRequest(
            job_id="demo-job-fs-cancelled",
            integration_id=fs.integration_id,
            scope_id=fs_scope.scope_id,
            idempotency_key="demo-seed-fs-cancelled",
            payload={"source": "demo_seed", "scopeSelector": fs_scope.resource_selector, "enumerationMode": "sample"},
            items=[
                {"object_identity": "/demo/legal-review/contract-draft.docx", "payload": {"readerStrategy": "proxy"}},
                {"object_identity": "/demo/legal-review/archive.zip", "payload": {"readerStrategy": "proxy"}},
            ],
        )
    )
    if fs_batch.job.state != "cancelled":
        job_service.cancel_job(fs_batch.job.job_id)

    seeded_jobs = [
        _summarize_job(job_service, job_service.get_job_or_404(gcs_batch.job.job_id)),
        _summarize_job(job_service, job_service.get_job_or_404(fs_batch.job.job_id)),
    ]
    return UIDemoSeedResponse(
        integrations=[gcs, fs],
        scopes=[gcs_scope, fs_scope],
        jobs=seeded_jobs,
    )


def _selector_key(value: str | None) -> str:
    return str(value or "").strip().strip("/")






def _protected_subpaths(selector: str, scopes: list[ProtectedScopeRecord]) -> list[dict[str, Any]]:
    from dsx_connect_v2.control_plane.service import normalize_selector
    parent = normalize_selector("path", selector).rstrip("/") + "/"
    children = []
    for scope in scopes:
        if scope.scope_type != "path" or not normalize_selector("path", scope.resource_selector).startswith(parent):
            continue
        policy = scope.post_scan_policy or {}
        children.append({"scope_id": scope.scope_id, "display_name": scope.display_name,
            "selector": scope.resource_selector, "enabled": scope.enabled,
            "policy_id": policy.get("policy_id"),
            "profile_name": policy.get("display_name") or policy.get("name") or policy.get("policy_id") or "Default Protection Profile"})
    return sorted(children, key=lambda child: child["selector"])


def _coverage_for_selector(selector: str, scopes: list[ProtectedScopeRecord]) -> tuple[str, str | None]:
    key = _selector_key(selector)
    for scope in scopes:
        candidates = {
            _selector_key(scope.resource_selector),
            _selector_key(scope.normalized_selector),
        }
        if key in candidates:
            return ("protected" if scope.enabled else "disabled"), scope.scope_id
    if any(child["enabled"] for child in _protected_subpaths(selector, scopes)):
        return "partial", None
    return "unprotected", None


def _remember_discovered_assets(control_plane, integration_id, payload, asset_type):
    db_url = getattr(control_plane.repo, "db_url", None)
    if not db_url or payload.get("unsupported") or payload.get("status") not in {None, "success"}:
        return
    from dsx_connect_v2.control_plane.coverage import ProtectionCoverageStore
    from dsx_connect_v2.control_plane.coverage_inventory import store_page
    with ProtectionCoverageStore(db_url)._connect() as conn:
        store_page(conn, integration_id, str(payload.get("asset_type") or asset_type), payload.get("assets") or [])


def _summarize_assets(
    *,
    integration_id: str,
    asset_payload: dict[str, Any],
    scopes: list[ProtectedScopeRecord],
    requested_type: str,
    requested_source: str,
) -> UIAssetDiscoveryResponse:
    asset_type = str(asset_payload.get("asset_type") or requested_type)
    assets: list[UIAssetSummary] = []
    for raw in asset_payload.get("assets") or []:
        if not isinstance(raw, dict):
            continue
        selector = str(raw.get("selector") or raw.get("id") or "").strip()
        if not selector:
            continue
        coverage_state, matching_scope_id = _coverage_for_selector(selector, scopes)
        assets.append(
            UIAssetSummary(
                id=str(raw.get("id") or selector),
                display_name=raw.get("display_name") or raw.get("displayName") or selector,
                selector=selector,
                coverage_state=coverage_state,
                matching_scope_id=matching_scope_id,
                protected_subpaths=_protected_subpaths(selector, scopes),
                metadata=raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {},
            )
        )
    return UIAssetDiscoveryResponse(
        integration_id=integration_id,
        asset_type=asset_type,
        source=asset_payload.get("source") or requested_source,
        status=asset_payload.get("status") or ("unsupported" if asset_payload.get("unsupported") else "success"),
        assets=assets,
        next_cursor=asset_payload.get("next_cursor") or asset_payload.get("nextCursor"),
        unsupported=bool(asset_payload.get("unsupported", False)),
        message=asset_payload.get("message"),
        required_permission=asset_payload.get("required_permission") or asset_payload.get("requiredPermission"),
    )


def _scope_policy(scopes_by_id: dict[str, ProtectedScopeRecord], scope_id: str | None) -> dict[str, Any]:
    if not scope_id:
        return {}
    scope = scopes_by_id.get(scope_id)
    return scope.post_scan_policy if scope is not None else {}


def _default_protection_profile_policy() -> dict[str, Any]:
    return {
        "policy_id": "policy-1",
        "display_name": "Default Protection Profile",
        "source": "implicit_default",
        "malicious_verdict": {"action": "detect_only", "tag_on_detect": True},
    }


def _policy_has_profile_config(policy: dict[str, Any]) -> bool:
    profile_keys = {
        "policy_id",
        "display_name",
        "name",
        "policy_name",
        "malicious_verdict",
        "verdict_actions",
        "auto_dianna_on_verdicts",
        "outcome_triggers",
        "non_compliant_treatment",
        "not_scanned_treatment",
        "remediation_plan_by_verdict",
        "result_delivery_policy",
        "delivery",
        "content_preservation_mode_by_verdict",
        "malicious",
        "suspicious",
        "not_scanned",
        "non_compliant",
    }
    return any(policy.get(key) not in (None, "", {}, []) for key in profile_keys)


def _with_default_profile(policy: dict[str, Any]) -> dict[str, Any]:
    return {**_default_protection_profile_policy(), **policy}


def _effective_scope_policy(
    *,
    integration: IntegrationRecord,
    scopes_by_id: dict[str, ProtectedScopeRecord],
    scope_id: str | None,
) -> dict[str, Any]:
    if not scope_id:
        return {}
    scope = scopes_by_id.get(scope_id)
    if scope is None:
        return {}
    if scope.post_scan_policy:
        policy = dict(scope.post_scan_policy)
        return policy if _policy_has_profile_config(policy) else _with_default_profile(policy)
    resolved = resolve_policy_runtime_config(integration.config, {}).model_dump(mode="json", exclude_none=True)
    if resolved:
        resolved.setdefault("policy_id", "policy-1")
        if resolved.get("policy_id") == "policy-1":
            resolved.setdefault("display_name", "Default Protection Profile")
            resolved.setdefault("source", "implicit_default")
        return resolved
    return _default_protection_profile_policy()


def _integration_protected_entity(integration: IntegrationRecord) -> int | None:
    runtime = parse_integration_runtime_config(integration.config)
    return runtime.scanner.protected_entity if runtime.scanner is not None else None


def _scope_protected_entity(scopes_by_id: dict[str, ProtectedScopeRecord], scope_id: str | None) -> int | None:
    policy = _scope_policy(scopes_by_id, scope_id)
    scanner = policy.get("scanner") if isinstance(policy, dict) else None
    if not isinstance(scanner, dict):
        return None
    value = scanner.get("protected_entity") or scanner.get("protectedEntity")
    return int(value) if value not in (None, "") else None


def _latest_jobs_by_scope(job_service: JobService, *, integration_ids: set[str], limit_per_integration: int = 200) -> dict[str, JobRecord]:
    latest: dict[str, JobRecord] = {}
    for integration_id in integration_ids:
        for job in job_service.list_jobs(integration_id=integration_id, limit=limit_per_integration):
            if not job.scope_id:
                continue
            existing = latest.get(job.scope_id)
            if existing is None or job.created_at > existing.created_at:
                latest[job.scope_id] = job
    return latest


def _protected_asset_last_scan(job_service: JobService, job: JobRecord | None, *, item_limit: int = 100) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    if job is None:
        return None, {}
    progress = job_service.get_job_progress(job.job_id, item_limit=item_limit)
    job = job_service.get_job_or_404(job.job_id)
    items = job_service.list_job_items(job_id=job.job_id, limit=item_limit)
    findings = _summarize_findings(items, sample_limit=item_limit)
    last_scan = {
        "job_id": job.job_id,
        "state": job.state,
        "job_type": job.job_type,
        "started_at": job.created_at.isoformat(),
        "finished_at": job.completed_at.isoformat() if job.completed_at is not None else None,
        "total_items": progress.total_items,
        "terminal_items": progress.terminal_items,
        "percent_complete": progress.percent_complete,
        "completed_items": progress.item_summary.completed,
        "failed_items": progress.item_summary.failed,
        "cancelled_items": progress.item_summary.cancelled,
    }
    return last_scan, findings.model_dump(mode="json")


def _summarize_protected_assets_for_integration(
    *,
    integration: IntegrationRecord,
    asset_response: UIAssetDiscoveryResponse,
    scopes_by_id: dict[str, ProtectedScopeRecord],
    job_service: JobService,
    latest_jobs_by_scope: dict[str, JobRecord],
) -> list[UIProtectedAssetSummary]:
    assets: list[UIProtectedAssetSummary] = []
    inherited_protected_entity = _integration_protected_entity(integration)
    for asset in asset_response.assets:
        last_scan, findings = _protected_asset_last_scan(
            job_service,
            latest_jobs_by_scope.get(asset.matching_scope_id or ""),
        )
        protected_entity = _scope_protected_entity(scopes_by_id, asset.matching_scope_id)
        assets.append(
            UIProtectedAssetSummary(
                integration_id=integration.integration_id,
                integration_display_name=integration.display_name,
                platform=integration.platform,
                asset_type=asset_response.asset_type,
                id=asset.id,
                display_name=asset.display_name,
                selector=asset.selector,
                coverage_state=asset.coverage_state,
                matching_scope_id=asset.matching_scope_id,
                protected_subpaths=asset.protected_subpaths,
                policy=_effective_scope_policy(
                    integration=integration,
                    scopes_by_id=scopes_by_id,
                    scope_id=asset.matching_scope_id,
                ),
                protected_entity=protected_entity,
                inherited_protected_entity=inherited_protected_entity,
                effective_protected_entity=protected_entity or inherited_protected_entity,
                last_scan=last_scan,
                findings=findings,
                metadata=asset.metadata,
            )
        )
    return assets


def _summarize_scope_backed_protected_assets_for_integration(
    *,
    integration: IntegrationRecord,
    scopes: list[ProtectedScopeRecord],
    asset_type: str,
    scopes_by_id: dict[str, ProtectedScopeRecord],
    job_service: JobService,
    latest_jobs_by_scope: dict[str, JobRecord],
) -> list[UIProtectedAssetSummary]:
    assets: list[UIProtectedAssetSummary] = []
    inherited_protected_entity = _integration_protected_entity(integration)
    for scope in scopes:
        last_scan, findings = _protected_asset_last_scan(
            job_service,
            latest_jobs_by_scope.get(scope.scope_id),
        )
        protected_entity = _scope_protected_entity(scopes_by_id, scope.scope_id)
        assets.append(
            UIProtectedAssetSummary(
                integration_id=integration.integration_id,
                integration_display_name=integration.display_name,
                platform=integration.platform,
                asset_type=asset_type,
                id=scope.normalized_selector or scope.resource_selector,
                display_name=scope.display_name,
                selector=scope.resource_selector,
                coverage_state="protected" if scope.enabled else "disabled",
                matching_scope_id=scope.scope_id,
                policy=_effective_scope_policy(
                    integration=integration,
                    scopes_by_id=scopes_by_id,
                    scope_id=scope.scope_id,
                ),
                protected_entity=protected_entity,
                inherited_protected_entity=inherited_protected_entity,
                effective_protected_entity=protected_entity or inherited_protected_entity,
                last_scan=last_scan,
                findings=findings,
                metadata={"source": "protected_scope"},
            )
        )
    return assets


def _normalize_asset_filter_mode(mode: str | None) -> str | None:
    if not mode:
        return None
    normalized = mode.strip().lower().replace("_", "-")
    if normalized in {"begins-with", "starts-with", "prefix"}:
        return "begins_with"
    if normalized in {"ends-with", "suffix"}:
        return "ends_with"
    if normalized in {"contains", "substring"}:
        return "contains"
    raise HTTPException(status_code=400, detail=f"unsupported_asset_filter_mode:{mode}")


def _asset_matches_filter(asset: UIProtectedAssetSummary, *, mode: str | None, value: str | None) -> bool:
    if not mode or not value:
        return True
    needle = value.strip().lower()
    if not needle:
        return True
    haystacks = [
        asset.display_name or "",
        asset.selector,
        asset.id,
    ]
    for candidate in haystacks:
        normalized = candidate.lower()
        if mode == "begins_with" and normalized.startswith(needle):
            return True
        if mode == "ends_with" and normalized.endswith(needle):
            return True
        if mode == "contains" and needle in normalized:
            return True
    return False


def _policy_source(integration: IntegrationRecord, scope: ProtectedScopeRecord) -> str | None:
    if scope.post_scan_policy:
        return "scope"
    runtime = parse_integration_runtime_config(integration.config)
    if runtime.policy is not None:
        return "integration"
    return None


def _policy_identity(integration: IntegrationRecord, scope: ProtectedScopeRecord, definition: dict[str, Any], source: str) -> str:
    if definition.get("policy_id"):
        return str(definition["policy_id"])
    if source == "integration":
        return f"integration:{integration.integration_id}"
    return f"scope:{scope.scope_id}"


def _policy_outcome_rules(definition: dict[str, Any]) -> dict[str, Any]:
    malicious = definition.get("malicious_verdict") or {}
    return {
        "malicious_action": malicious.get("action"),
        "outcome_triggers": definition.get("outcome_triggers") or {},
        "non_compliance": definition.get("non_compliance") or {},
        "auto_dianna_on_verdicts": definition.get("auto_dianna_on_verdicts") or [],
        "non_compliant_treatment": definition.get("non_compliant_treatment"),
        "not_scanned_treatment": definition.get("not_scanned_treatment"),
        "remediation_verdicts": sorted((definition.get("remediation_plan_by_verdict") or {}).keys()),
        "result_delivery_policy": definition.get("result_delivery_policy") or {},
    }


def _list_policy_summaries(control_plane: ControlPlaneService, *, integration_id: str | None = None, include_assignments: bool = True) -> list[UIPolicySummary]:
    integrations = control_plane.list_integrations()
    if integration_id is not None:
        integrations = [integration for integration in integrations if integration.integration_id == integration_id]
    integrations_by_id = {integration.integration_id: integration for integration in integrations}
    scopes = [
        scope
        for scope in control_plane.list_scopes()
        if scope.integration_id in integrations_by_id
    ]
    policies: dict[str, UIPolicySummary] = {}
    for scope in scopes:
        integration = integrations_by_id[scope.integration_id]
        source = _policy_source(integration, scope)
        if source is None:
            continue
        resolved = resolve_policy_runtime_config(integration.config, scope.post_scan_policy)
        definition = resolved.model_dump(mode="json", exclude_none=True)
        if not definition:
            continue
        policy_id = _policy_identity(integration, scope, definition, source)
        assignment = UIPolicyAssignmentSummary(
            integration_id=integration.integration_id,
            integration_display_name=integration.display_name,
            scope_id=scope.scope_id,
            scope_display_name=scope.display_name,
            selector=scope.resource_selector,
            enabled=scope.enabled,
            source=source,
        )
        existing = policies.get(policy_id)
        if existing is None:
            existing = UIPolicySummary(
                policy_id=policy_id,
                display_name=str(scope.post_scan_policy.get("display_name")
                                 or (integration.config.get("policy") or {}).get("display_name")
                                 or definition.get("policy_id") or scope.display_name or integration.display_name),
                status="active" if scope.enabled else "disabled",
                definition=definition,
                outcome_rules=_policy_outcome_rules(definition),
                updated_at=scope.updated_at.isoformat(),
            )
            policies[policy_id] = existing
        if include_assignments:
            existing.assignments.append(assignment)
        existing.assigned_assets += 1
        if assignment.enabled:
            existing.status = "active"
        if existing.updated_at is None or scope.updated_at.isoformat() > existing.updated_at:
            existing.updated_at = scope.updated_at.isoformat()
    return sorted(policies.values(), key=lambda policy: policy.display_name.lower())


@router.get("", include_in_schema=False, response_class=HTMLResponse)
async def operator_console() -> HTMLResponse:
    return HTMLResponse(_load_operator_console_html())


@router.get("/", include_in_schema=False, response_class=HTMLResponse)
async def operator_console_slash() -> HTMLResponse:
    return HTMLResponse(_load_operator_console_html())


@router.get("/meta", response_model=UIMetaResponse)
async def get_ui_meta() -> UIMetaResponse:
    display_name = f"DSX-Connect v{DSX_CONNECT_VERSION}"
    return UIMetaResponse(
        version=DSX_CONNECT_VERSION,
        display_name=display_name,
        scanner_protected_entity=settings.scanner.protected_entity,
    )


@router.get("/status")
async def ui_status() -> dict:
    return {
        "surface": "ui",
        "service": settings.service_name,
        "intended_callers": [
            "browser_frontend",
            "desktop_frontend",
            "operator_ui",
        ],
        "notes": "UI routes are presentation-oriented and must remain separate from control-plane and execution contracts.",
    }


@router.get("/dsxa/status", response_model=UIDsxaStatusResponse)
async def dsxa_status() -> UIDsxaStatusResponse:
    return _probe_dsxa_status()


@router.post("/demo/seed", response_model=UIDemoSeedResponse)
async def seed_ui_demo_data(
    control_plane: ControlPlaneService = Depends(get_control_plane_service),
    job_service: JobService = Depends(get_job_service),
) -> UIDemoSeedResponse:
    return await _seed_demo_data(control_plane, job_service)


@router.get("/integrations", response_model=list[UIIntegrationSummary])
async def list_ui_integrations(
    service: ControlPlaneService = Depends(get_control_plane_service),
) -> list[UIIntegrationSummary]:
    return _list_ui_integration_summaries(service)


@router.get("/assets/connectors", response_model=UIAssetsConnectorsResponse)
async def list_asset_connectors(
    service: ControlPlaneService = Depends(get_control_plane_service),
) -> UIAssetsConnectorsResponse:
    return UIAssetsConnectorsResponse(connectors=_list_ui_integration_summaries(service))


@router.post("/integrations", response_model=IntegrationRecord)
async def create_ui_integration(
    payload: IntegrationCreate,
    control_plane: ControlPlaneService = Depends(get_control_plane_service),
) -> IntegrationRecord:
    return control_plane.create_integration(payload)


@router.patch("/integrations/{integration_id}", response_model=IntegrationRecord)
async def update_ui_integration(
    integration_id: str,
    payload: IntegrationUpdate,
    control_plane: ControlPlaneService = Depends(get_control_plane_service),
) -> IntegrationRecord:
    return control_plane.update_integration(integration_id, payload)


@router.patch("/integrations/{integration_id}/scanner-binding", response_model=IntegrationRecord)
async def update_ui_integration_scanner_binding(
    integration_id: str,
    payload: UIScannerBindingUpdate,
    control_plane: ControlPlaneService = Depends(get_control_plane_service),
) -> IntegrationRecord:
    integration = control_plane.get_integration_or_404(integration_id)
    config = dict(integration.config or {})
    scanner = dict(config.get("scanner") or {})
    if payload.protected_entity is None:
        scanner.pop("protected_entity", None)
    else:
        scanner["protected_entity"] = payload.protected_entity
    if scanner:
        config["scanner"] = scanner
    else:
        config.pop("scanner", None)
    return control_plane.update_integration(integration_id, IntegrationUpdate(config=config))


@router.post("/integrations/{integration_id}/enabled", response_model=IntegrationRecord)
async def set_ui_integration_enabled(
    integration_id: str,
    payload: UIToggleEnabledRequest,
    control_plane: ControlPlaneService = Depends(get_control_plane_service),
) -> IntegrationRecord:
    return control_plane.update_integration(integration_id, IntegrationUpdate(enabled=payload.enabled))


@router.get("/overview", response_model=UIOverview)
def get_ui_overview(
    integration_id: str | None = None,
    control_plane: ControlPlaneService = Depends(get_control_plane_service),
    job_service: JobService = Depends(get_job_service),
) -> UIOverview:
    summaries = _list_ui_integration_summaries(control_plane)
    scopes = control_plane.list_scopes()
    if integration_id is not None:
        summaries = [row for row in summaries if row.integration.integration_id == integration_id]
        scopes = [scope for scope in scopes if scope.integration_id == integration_id]
    jobs = [job for job in job_service.list_jobs(integration_id=integration_id, limit=50)
            if job.job_type != bulk_protection.JOB_TYPE]
    job_summaries = [_summarize_job(job_service, job) for job in jobs]
    return UIOverview(
        integrations=summaries, scopes=scopes, jobs=jobs, job_summaries=job_summaries,
        scan_scheduler_enabled=settings.scan_scheduler_enabled,
    )


@router.get("/jobs", response_model=list[UIJobSummary])
async def list_ui_jobs(
    integration_id: str | None = None,
    state: str | None = None,
    limit: int = 50,
    job_service: JobService = Depends(get_job_service),
) -> list[UIJobSummary]:
    jobs = job_service.list_jobs(integration_id=integration_id, state=state, limit=limit)
    return [_summarize_job(job_service, job) for job in jobs]


@router.get("/scan-results", response_model=UIScanResultsResponse)
def list_scan_results(
    request: Request,
    response: Response,
    completed_start: datetime | None = None,
    completed_end: datetime | None = None,
    job_id: str | None = None,
    integration_id: str | None = None,
    state: str | None = None,
    integration_ids: list[str] = Query(default=[], max_length=5),
    limit: int = Query(default=50, ge=1, le=200),
    item_limit: int = Query(default=100, ge=1, le=1000),
    stats_item_limit: int = Query(default=1000, ge=1, le=5000),
    job_service: JobService = Depends(get_job_service),
    control_plane: ControlPlaneService = Depends(get_control_plane_service),
) -> UIScanResultsResponse:
    matching_jobs = None
    if (completed_start is None) != (completed_end is None):
        raise HTTPException(status_code=422, detail="completed_start and completed_end must be provided together")
    if integration_ids and completed_start is None:
        raise HTTPException(status_code=422, detail="A completed interval is required for multiple connectors")
    if completed_start is not None:
        _validate_scan_interval(completed_start, completed_end)
        from dsx_connect_v2.jobs.dashboard import dashboard_scan_job_ids
        ids = dashboard_scan_job_ids(
            job_service.repo, completed_start, completed_end, integration_id, frozenset(integration_ids),
        )
        jobs = [job for key in ids if (job_id is None or key == job_id)
                if (job := job_service.repo.get_job(key)) is not None]
        jobs = [job for job in jobs if (integration_id is None or job.integration_id == integration_id)
                and (state is None or job.state == state)]
        jobs.sort(key=lambda job: (job.created_at, job.job_id), reverse=True)
        matching_jobs = len(jobs)
        jobs = jobs[:limit]
    elif job_id is not None:
        job = job_service.repo.get_job(job_id)
        jobs = [job] if job and (integration_id is None or job.integration_id == integration_id) and (state is None or job.state == state) else []
    else:
        jobs = job_service.list_jobs(integration_id=integration_id, state=state, limit=limit)
    jobs = [job for job in jobs if job.job_type != bulk_protection.JOB_TYPE]
    integration_names = {i.integration_id: i.display_name for i in control_plane.list_integrations()}
    target_integrations = {i.integration_id: i for i in control_plane.list_integrations()}
    target_scopes = control_plane.list_scopes()
    scope_names = {s.scope_id: s.display_name for s in target_scopes}
    storage_platforms = {"gcs", "s3", "aws_s3", "azure", "azure_blob", "azure_blob_storage"}
    asset_names = {
        scope.scope_id: scope.resource_selector
        if target_integrations.get(scope.integration_id) and target_integrations[scope.integration_id].platform in storage_platforms
        else scope.display_name
        for scope in target_scopes
    }
    revisions = job_service.repo.scan_result_revisions([job.job_id for job in jobs])
    job_keys = [(job.job_id, job.model_dump_json(), revisions[job.job_id], item_limit, stats_item_limit)
                for job in jobs]
    revision_data = ("scan-results-v1", sorted(request.query_params.multi_items()), matching_jobs,
                     job_keys, sorted(integration_names.items()), sorted(scope_names.items()), sorted(asset_names.items()))
    digest = hashlib.sha256(json.dumps(revision_data).encode()).hexdigest()
    etag = 'W/"' + digest + '"'
    headers = {"ETag": etag, "Cache-Control": "private, no-cache"}
    validators = [value.strip().removeprefix("W/")
                  for value in request.headers.get("if-none-match", "").split(",")]
    if "*" in validators or etag.removeprefix("W/") in validators:
        return Response(status_code=304, headers=headers)
    response.headers.update(headers)
    cache = request.app.state.scan_result_cache
    results = [cache.get(key, lambda job=job: _summarize_scan_result(
        job_service, job, item_limit=item_limit, stats_item_limit=stats_item_limit,
    )) for job, key in zip(jobs, job_keys)]
    for result in results:
        result.target.connector_name = integration_names.get(result.job.integration_id) or result.job.payload.get("connectorName")
        result.target.scope_name = scope_names.get(result.job.scope_id)
        result.target.asset_name = asset_names.get(result.job.scope_id)
    return UIScanResultsResponse(
        matching_jobs=matching_jobs,
        results=results,
        stats=_summarize_scan_results_stats(results),
    )


class UIProfileValidationRequest(BaseModel):
    definition: dict[str, Any]


@router.post("/policies/validate")
def validate_profile(payload: UIProfileValidationRequest):
    from dsx_connect_v2.control_plane.config_models import parse_policy_runtime_config
    from shared.protection.filters import ProtectionFilter
    try:
        policy = parse_policy_runtime_config(payload.definition)
        selection = ProtectionFilter(policy.model_dump(mode="json", exclude_none=True))
    except ValueError as exc:
        raise HTTPException(422, "Invalid filter or quarantine path. Use bare include patterns such as dsx-connect/*, inline rsync +/− rules, or --include/--exclude/--filter/-f arguments. External rule files, transfer options, and unsupported modifiers are not accepted.") from exc
    return {"status": "success", "always_excluded": list(selection.quarantine)}


@router.post("/policies/test-selection")
def test_profile_selection(
    payload: UISelectionTestRequest,
    control_plane: ControlPlaneService = Depends(get_control_plane_service),
) -> dict:
    """Read a bounded metadata sample; never save policy or submit scan work."""
    from shared.protection.filters import relative_path
    from dsx_connect_v2.control_plane.config_models import parse_policy_runtime_config
    try:
        definition = parse_policy_runtime_config(payload.definition).model_dump(mode="json", exclude_none=True)
        scope = control_plane.get_scope_or_404(payload.scope_id)
        integration = control_plane.get_integration_or_404(scope.integration_id)
        draft_scope = scope.model_copy(update={"post_scan_policy": definition})
        accept, _ = _protection_listing_predicate(draft_scope, integration)
    except ValueError as exc:
        raise HTTPException(422, "Invalid file-selection rules or quarantine path") from exc
    instances = control_plane.list_connector_instances(integration_id=scope.integration_id)
    base_url, connector_name = _connector_asset_endpoint(integration, instances)
    selection_policy = _connector_selection_policy(draft_scope, integration, instances)
    cursor = None
    seen = set()
    samples = []
    pages = 0
    has_more = False
    warning = None
    deadline = monotonic() + 8
    for _ in range(12):
        remaining = deadline - monotonic()
        if remaining <= 0:
            has_more = True
            break
        if cursor in seen:
            raise HTTPException(502, "Connector pagination did not advance")
        seen.add(cursor)
        # Use the same connector-side selection as a real enumeration. Legacy
        # connectors retain bounded core-side filtering before the sample limit.
        try:
            page = _fetch_connector_objects_page(base_url, connector_name,
                scope=scope.resource_selector, limit=(10-len(samples)) if selection_policy is not None else 100, cursor=cursor,
                **({"protection_policy": selection_policy} if selection_policy is not None else {}),
                timeout_seconds=min(5, remaining))
        except HTTPException:
            if not samples:
                raise
            page = None
        if not page or page.get("unsupported") or str(page.get("status", "success")).lower() != "success":
            if samples or monotonic() >= deadline:
                has_more = True
                warning = "Preview stopped before enumeration finished; showing the samples collected."
                break
            raise HTTPException(502, "Connector could not provide a file sample")
        pages += 1
        processed = 0
        for processed, item in enumerate(page.get("objects") or [], 1):
            if not isinstance(item, dict) or not item.get("identity"):
                continue
            if not accept(item):
                continue
            metadata = item.get("metadata") or {}
            data = {"path": item.get("location")}
            if metadata.get("issue_key") and metadata.get("filename"):
                data["protectionPath"] = metadata["issue_key"] + "/" + metadata["filename"]
            try:
                path = relative_path(scope.resource_selector, item["identity"], data, platform=integration.platform)
            except ValueError as exc:
                raise HTTPException(422, "Connector did not provide a usable scope-relative file path") from exc
            samples.append({"path": path, "included": True, "size_bytes": item.get("size_in_bytes")})
            if len(samples) == 10:
                break
        cursor = page.get("next_cursor") or page.get("nextCursor")
        has_more = bool(cursor) or len(page.get("objects") or []) > processed
        if len(samples) == 10 or not cursor:
            break
    return {"scope_id": scope.scope_id, "scope_name": scope.display_name,
            "samples": samples, "sample_limit": 10, "has_more": has_more, "pages": pages, "warning": warning,
            "included": len(samples),
            "filter_execution": "connector" if selection_policy is not None else "control_plane"}


@router.get("/policies/{policy_id}/assignments")
def list_policy_assignments(
    policy_id: str,
    query: str = Query(default="", max_length=256),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    control_plane: ControlPlaneService = Depends(get_control_plane_service),
) -> dict:
    integrations = {row.integration_id: row for row in control_plane.list_integrations()}
    matches = 0
    page = []
    needle = query.strip().casefold()
    for scope in sorted(control_plane.list_scopes(), key=lambda row: row.scope_id):
        integration = integrations.get(scope.integration_id)
        if integration is None:
            continue
        source = _policy_source(integration, scope)
        if source is None:
            continue
        definition = resolve_policy_runtime_config(integration.config, scope.post_scan_policy).model_dump(mode="json", exclude_none=True)
        if _policy_identity(integration, scope, definition, source) != policy_id:
            continue
        if needle and needle not in " ".join((integration.display_name, scope.display_name, scope.resource_selector)).casefold():
            continue
        if offset <= matches < offset + limit:
            page.append(UIPolicyAssignmentSummary(
                integration_id=integration.integration_id, integration_display_name=integration.display_name,
                scope_id=scope.scope_id, scope_display_name=scope.display_name,
                selector=scope.resource_selector, enabled=scope.enabled, source=source).model_dump())
        matches += 1
    return {"assignments": page, "total": matches, "offset": offset, "limit": limit}


@router.get("/policies", response_model=UIPoliciesResponse)
async def list_policies(
    integration_id: str | None = None,
    include_assignments: bool = True,
    control_plane: ControlPlaneService = Depends(get_control_plane_service),
) -> UIPoliciesResponse:
    return UIPoliciesResponse(policies=_list_policy_summaries(control_plane, integration_id=integration_id, include_assignments=include_assignments))


@router.get("/integrations/{integration_id}/assets", response_model=UIAssetDiscoveryResponse)
async def discover_integration_assets(
    integration_id: str,
    asset_type: str = Query(default="auto", alias="type"),
    source: str = Query(default="all"),
    limit: int = Query(default=100, ge=1, le=1000),
    cursor: str | None = Query(default=None),
    asset_filter_mode: str | None = Query(default=None),
    asset_filter_value: str | None = Query(default=None),
    control_plane: ControlPlaneService = Depends(get_control_plane_service),
) -> UIAssetDiscoveryResponse:
    normalized_filter_mode = _normalize_asset_filter_mode(asset_filter_mode)
    integration = control_plane.get_integration_or_404(integration_id)
    effective_asset_type = _effective_asset_type(asset_type, integration)
    base_url, connector_name = _connector_asset_endpoint(
        integration,
        control_plane.list_connector_instances(integration_id=integration_id),
    )
    asset_payload = await run_in_threadpool(_fetch_connector_assets,
        base_url,
        connector_name,
        asset_type=effective_asset_type,
        source=source,
        limit=limit,
        cursor=cursor,
        asset_filter_mode=normalized_filter_mode,
        asset_filter_value=asset_filter_value,
    )
    _remember_discovered_assets(control_plane, integration_id, asset_payload, effective_asset_type)
    scopes = control_plane.list_scopes(integration_id=integration_id)
    return _summarize_assets(
        integration_id=integration_id,
        asset_payload=asset_payload,
        scopes=scopes,
        requested_type=effective_asset_type,
        requested_source=source,
    )


def _asset_scan_schedules(
    job_service: JobService, scopes: list[ProtectedScopeRecord],
) -> dict[str, ScanSchedule]:
    if not settings.scan_scheduler_enabled:
        return {}
    return _scan_schedule_store(job_service).list_for_scopes([scope.scope_id for scope in scopes])


def _scope_has_monitoring(scope: ProtectedScopeRecord | None) -> bool:
    return bool(scope and scope.enabled and scope.mode == "monitor")


def _scope_schedule_status(scope: ProtectedScopeRecord, schedule: ScanSchedule | None) -> str:
    if schedule is None:
        return "none"
    return "scheduled" if schedule.enabled and scope.enabled else "paused"


_SCOPE_VIEW_CURSOR = "@protected-scopes"


def _list_configured_scope_assets(
    *, scopes, integrations, schedules, schedule_status, monitoring, coverage_state,
    filter_mode, filter_value, asset_type, descending, cursor_map, limit, job_service,
) -> UIAssetsProtectedResponse:
    integrations_by_id = {integration.integration_id: integration for integration in integrations}
    matching = []
    for scope in scopes:
        schedule = schedules.get(scope.scope_id)
        if schedule_status and _scope_schedule_status(scope, schedule) not in schedule_status:
            continue
        monitoring_configured = _scope_has_monitoring(scope)
        if monitoring and monitoring_configured != (monitoring == "on"):
            continue
        if coverage_state and ("protected" if scope.enabled else "disabled") not in coverage_state:
            continue
        integration = integrations_by_id[scope.integration_id]
        asset, = _summarize_scope_backed_protected_assets_for_integration(
            integration=integration, scopes=[scope], asset_type=_effective_asset_type(asset_type, integration),
            scopes_by_id={scope.scope_id: scope}, job_service=job_service, latest_jobs_by_scope={},
        )
        asset.scan_schedule = schedule
        asset.monitoring_configured = monitoring_configured
        if _asset_matches_filter(asset, mode=filter_mode, value=filter_value):
            matching.append(asset)
    if schedule_status == {"scheduled"}:
        def next_run_key(asset: UIProtectedAssetSummary) -> tuple[bool, float, str]:
            next_run = asset.scan_schedule.next_run_at if asset.scan_schedule else None
            timestamp = next_run.timestamp() if next_run else 0.0
            return next_run is None, -timestamp if descending else timestamp, asset.matching_scope_id or ""

        matching.sort(key=next_run_key)
    raw_offset = (cursor_map or {}).get(_SCOPE_VIEW_CURSOR) or "0"
    if not raw_offset.isascii() or not raw_offset.isdigit() or len(raw_offset) > 10:
        raise HTTPException(422, "Invalid protected scope cursor")
    offset = int(raw_offset)
    page = matching[offset:offset + limit]
    latest = _latest_jobs_by_scope(job_service, integration_ids={asset.integration_id for asset in page}) if page else {}
    for asset in page:
        asset.last_scan, asset.findings = _protected_asset_last_scan(job_service, latest.get(asset.matching_scope_id or ""))
    following = offset + len(page)
    return UIAssetsProtectedResponse(
        assets=page,
        next_cursors={_SCOPE_VIEW_CURSOR: str(following) if following < len(matching) else None},
    )


def _protected_asset_count(control_plane, integrations, scopes):
    from dsx_connect_v2.control_plane.coverage import ProtectionCoverageStore
    selected = {row.integration_id for row in integrations if row.enabled}
    db_url = getattr(control_plane.repo, "db_url", None)
    if db_url:
        return ProtectionCoverageStore(db_url).protected_count(selected)
    # In-memory mode has only configured inventory, deduplicated just like coverage.
    return len({(row.integration_id, row.resource_selector.strip().strip('/'))
                for row in scopes if row.enabled and row.integration_id in selected})


def _protected_asset_counts(control_plane, integrations, scopes):
    db_url = getattr(control_plane.repo, "db_url", None)
    if db_url:
        from dsx_connect_v2.control_plane.coverage import ProtectionCoverageStore
        return ProtectionCoverageStore(db_url).asset_counts({row.integration_id for row in integrations})
    return {'discovered': 0, 'protected': _protected_asset_count(control_plane, integrations, scopes)}


@router.get("/assets/protected", response_model=UIAssetsProtectedResponse)
def list_protected_assets(
    connector_type: str | None = Query(default=None),
    integration_id: str | None = Query(default=None),
    integration_ids: list[str] = Query(default=[]),
    cursors: str | None = Query(default=None),
    asset_type: str = Query(default="auto", alias="type"),
    source: str = Query(default="all"),
    coverage_state: str | None = Query(default=None),
    coverage_states: list[Literal["unprotected", "protected", "partial", "disabled", "unknown"]] = Query(default=[]),
    schedule_statuses: list[Literal["scheduled", "paused", "none"]] = Query(default=[]),
    schedule_status: Literal["scheduled", "paused", "none"] | None = None,
    monitoring: Literal["on", "off"] | None = None,
    next_run_order: Literal["asc", "desc"] = "asc",
    limit: int = Query(default=100, ge=1, le=1000),
    cursor: str | None = Query(default=None),
    asset_filter_mode: str | None = Query(default=None),
    asset_filter_value: str | None = Query(default=None),
    control_plane: ControlPlaneService = Depends(get_control_plane_service),
    job_service: JobService = Depends(get_job_service),
) -> UIAssetsProtectedResponse:
    normalized_filter_mode = _normalize_asset_filter_mode(asset_filter_mode)
    cursor_map = None
    if cursors is not None:
        try:
            cursor_map = json.loads(cursors)
        except (ValueError, TypeError):
            raise HTTPException(422, "Invalid connector cursors")
        if not isinstance(cursor_map, dict) or len(cursor_map) > 1000 or any(not isinstance(k, str) or (v is not None and not isinstance(v, str)) for k, v in cursor_map.items()):
            raise HTTPException(422, "Connector cursors must map connector IDs to strings or null")
    if len(integration_ids) > 1000:
        raise HTTPException(422, "Select at most 1,000 connectors")
    integrations = control_plane.list_integrations()
    if integration_ids:
        integrations = [integration for integration in integrations if integration.integration_id in integration_ids]
    if integration_id is not None:
        integrations = [integration for integration in integrations if integration.integration_id == integration_id]
    if connector_type is not None:
        integrations = [integration for integration in integrations if integration.platform == connector_type]

    selected_integration_ids = {integration.integration_id for integration in integrations}
    scopes = [scope for scope in control_plane.list_scopes() if scope.integration_id in selected_integration_ids]
    schedules = _asset_scan_schedules(job_service, scopes)
    scopes_by_id = {scope.scope_id: scope for scope in scopes}
    latest_jobs = {}
    assets: list[UIProtectedAssetSummary] = []
    unsupported_integrations: list[str] = []
    failed_integrations: list[dict[str, Any]] = []
    # An empty map begins a bounded multi-connector page. Null marks an exhausted connector.
    paged = cursor_map is not None
    if cursor_map == {}:
        cursor_map = {integration.integration_id: "" for integration in integrations}
    next_cursors: dict[str, str | None] = {integration.integration_id: cursor_map.get(integration.integration_id) for integration in integrations} if paged else {}
    normalized_coverage_state = set(coverage_states)
    legacy_coverage = str(coverage_state or "").strip().lower()
    if legacy_coverage and legacy_coverage != "all":
        normalized_coverage_state.add(legacy_coverage)
    selected_schedule_statuses = set(schedule_statuses)
    if schedule_status:
        selected_schedule_statuses.add(schedule_status)

    # Scheduled and monitoring scopes come from the control plane. Filtering
    # and ordering them here includes scopes whose connector discovery is down.
    configured_coverage_only = bool(normalized_coverage_state) and normalized_coverage_state <= {"protected", "disabled"}
    if configured_coverage_only or (selected_schedule_statuses and "none" not in selected_schedule_statuses) or monitoring == "on":
        result = _list_configured_scope_assets(
            scopes=scopes, integrations=integrations, schedules=schedules, schedule_status=selected_schedule_statuses,
            monitoring=monitoring, coverage_state=normalized_coverage_state, filter_mode=normalized_filter_mode,
            filter_value=asset_filter_value, asset_type=asset_type, descending=next_run_order == "desc", cursor_map=cursor_map,
            limit=limit, job_service=job_service,
        )
        counts = _protected_asset_counts(control_plane, integrations, scopes)
        support = {row.integration_id: control_plane.monitoring_supported(row.integration_id) for row in integrations}
        for asset in result.assets:
            asset.monitoring_supported = support[asset.integration_id]
        result.protected_asset_count = counts["protected"]
        result.discovered_asset_count = counts["discovered"]
        return result

    for integration in integrations:
        if paged and len(assets) >= limit:
            break
        if cursor_map is not None and cursor_map.get(integration.integration_id) is None:
            next_cursors[integration.integration_id] = None
            continue
        latest_jobs.update(_latest_jobs_by_scope(job_service, integration_ids={integration.integration_id}))
        integration_scopes = [scope for scope in scopes if scope.integration_id == integration.integration_id]
        effective_asset_type = _effective_asset_type(asset_type, integration)
        connector_cursor = cursor_map[integration.integration_id] if paged else cursor
        scope_offset = int(connector_cursor.split(":", 1)[1]) if connector_cursor and connector_cursor.startswith("scopes:") and connector_cursor.split(":", 1)[1].isdigit() else 0
        base_url, connector_name = _connector_asset_endpoint(
            integration,
            control_plane.list_connector_instances(integration_id=integration.integration_id),
        )
        try:
            asset_payload = {"unsupported": True, "asset_type": effective_asset_type, "assets": []} if scope_offset else _fetch_connector_assets(
                base_url,
                connector_name,
                asset_type=effective_asset_type,
                source=source,
                limit=max(1, limit - len(assets)) if paged else limit,
                cursor=connector_cursor or None,
                asset_filter_mode=normalized_filter_mode,
                asset_filter_value=asset_filter_value,
            )
        except HTTPException as exc:
            failed_integrations.append({"integration_id": integration.integration_id, "detail": exc.detail})
            next_cursors[integration.integration_id] = None
            if not selected_schedule_statuses:
                continue
            # Mixed schedule choices still include known scopes when discovery is unavailable.
            asset_payload = {"unsupported": True, "asset_type": effective_asset_type, "assets": []}

        _remember_discovered_assets(control_plane, integration.integration_id, asset_payload, effective_asset_type)
        asset_response = _summarize_assets(
            integration_id=integration.integration_id,
            asset_payload=asset_payload,
            scopes=integration_scopes,
            requested_type=effective_asset_type,
            requested_source=source,
        )
        next_cursors[integration.integration_id] = asset_response.next_cursor
        if asset_response.unsupported:
            unsupported_integrations.append(integration.integration_id)
        if asset_response.unsupported and not asset_response.assets:
            integration_assets = _summarize_scope_backed_protected_assets_for_integration(
                integration=integration,
                scopes=integration_scopes,
                asset_type=asset_response.asset_type,
                scopes_by_id=scopes_by_id,
                job_service=job_service,
                latest_jobs_by_scope=latest_jobs,
            )
        else:
            integration_assets = _summarize_protected_assets_for_integration(
                integration=integration,
                asset_response=asset_response,
                scopes_by_id=scopes_by_id,
                job_service=job_service,
                latest_jobs_by_scope=latest_jobs,
            )
        for asset in integration_assets:
            scope = scopes_by_id.get(asset.matching_scope_id or "")
            asset.monitoring_configured = _scope_has_monitoring(scope)
            asset.scan_schedule = schedules.get(asset.matching_scope_id or "")
        if selected_schedule_statuses:
            integration_assets = [asset for asset in integration_assets
                if _scope_schedule_status(scopes_by_id.get(asset.matching_scope_id or ""), asset.scan_schedule) in selected_schedule_statuses]
        if monitoring == "off":
            integration_assets = [asset for asset in integration_assets if not asset.monitoring_configured]
        if normalized_coverage_state:
            integration_assets = [
                asset for asset in integration_assets if asset.coverage_state in normalized_coverage_state
            ]
        if normalized_filter_mode and asset_filter_value:
            integration_assets = [
                asset
                for asset in integration_assets
                if _asset_matches_filter(asset, mode=normalized_filter_mode, value=asset_filter_value)
            ]
        if paged and asset_response.unsupported and not asset_response.assets:
            remaining = limit - len(assets)
            total_scopes = len(integration_assets)
            integration_assets = integration_assets[scope_offset:scope_offset + remaining]
            following = scope_offset + len(integration_assets)
            next_cursors[integration.integration_id] = f"scopes:{following}" if following < total_scopes else None
        support = control_plane.monitoring_supported(integration.integration_id)
        for asset in integration_assets:
            asset.monitoring_supported = support
        assets.extend(integration_assets)

    counts = _protected_asset_counts(control_plane, integrations, scopes)
    return UIAssetsProtectedResponse(
        protected_asset_count=counts["protected"],
        discovered_asset_count=counts["discovered"],
        assets=assets,
        unsupported_integrations=unsupported_integrations,
        failed_integrations=failed_integrations,
        next_cursors=next_cursors,
    )


@router.post("/assets/bulk-protection/preview")
def preview_bulk_protection(
    payload: UIBulkProtectionRequest,
    control_plane: ControlPlaneService = Depends(get_control_plane_service),
    job_service: JobService = Depends(get_job_service),
) -> dict:
    if payload.action not in {"apply", "disable", "scan"}:
        raise HTTPException(422, "Action must be apply, disable, or scan")
    targets = [target.model_dump() for target in payload.targets]
    if payload.all_matching:
        selected_ids = list(dict.fromkeys(payload.integration_ids or ([payload.integration_id] if payload.integration_id else [])))
        if not selected_ids or targets:
            raise HTTPException(422, "Choose connectors for all matching assets; do not supply explicit targets")
        for selected_id in selected_ids:
            integration = control_plane.get_integration_or_404(selected_id)
            scopes = control_plane.list_scopes(integration_id=integration.integration_id)
            base_url, name = _connector_asset_endpoint(integration, control_plane.list_connector_instances(integration_id=integration.integration_id))
            cursor, seen, pages = None, set(), 0
            while True:
                pages += 1
                if pages > 100:
                    raise HTTPException(422, "Discovery exceeded 100 pages; narrow the filters")
                page = _fetch_connector_assets(base_url, name, asset_type=_effective_asset_type("auto", integration),
                    source="all", limit=1000, cursor=cursor,
                    asset_filter_mode="contains" if payload.asset_filter_value else None,
                    asset_filter_value=payload.asset_filter_value)
                response = _summarize_assets(integration_id=integration.integration_id, asset_payload=page,
                    scopes=scopes, requested_type=_effective_asset_type("auto", integration), requested_source="all")
                if response.unsupported or response.status != "success":
                    raise HTTPException(409, f"Complete discovery is unavailable for {integration.display_name}; select explicit assets or exclude this connector")
                for asset in response.assets:
                    if payload.coverage_state and asset.coverage_state != payload.coverage_state:
                        continue
                    if payload.asset_filter_value and payload.asset_filter_value.casefold() not in (asset.display_name or asset.selector).casefold() and payload.asset_filter_value.casefold() not in asset.selector.casefold():
                        continue
                    targets.append({"integration_id": integration.integration_id, "selector": asset.selector, "display_name": asset.display_name})
                if len(targets) > bulk_protection.MAX_TARGETS:
                    raise HTTPException(422, "More than 10,000 matches; narrow the filters")
                cursor = response.next_cursor
                if not cursor:
                    break
                if cursor in seen:
                    raise HTTPException(409, "Discovery repeated a page; selection was not completed")
                seen.add(cursor)
    return bulk_protection.prepare(control_plane, job_service, targets, action=payload.action,
        policy=payload.policy, replace_existing=payload.replace_existing)


@router.post("/assets/bulk-protection/{operation_id}/apply", status_code=202)
def apply_bulk_protection(
    operation_id: str,
    background_tasks: BackgroundTasks,
    control_plane: ControlPlaneService = Depends(get_control_plane_service),
    job_service: JobService = Depends(get_job_service),
) -> dict:
    job = job_service.get_job_or_404(operation_id)
    if job.job_type != bulk_protection.JOB_TYPE:
        raise HTTPException(404, "Bulk operation not found")
    if utcnow() - job.created_at > timedelta(minutes=30):
        raise HTTPException(409, "Review expired; create a fresh selection")
    if not job_service.repo.claim_protection_job(operation_id, "planned", "queued"):
        raise HTTPException(409, "This operation is already submitted or no longer available")
    def start_scan(scope_id):
        return asyncio.run(scan_scope_selector(scope_id, UIScopeScanRequest(payload={"deferPublish": True}), control_plane, job_service))
    background_tasks.add_task(bulk_protection.execute, control_plane, job_service, operation_id, start_scan)
    return {"operation_id": operation_id, "state": "queued"}


@router.get("/assets/bulk-protection")
def recent_bulk_protection(job_service: JobService = Depends(get_job_service)) -> dict:
    return {"operations": [bulk_protection.describe(job_service, job.job_id) for job in job_service.list_jobs(limit=500)
        if job.job_type == bulk_protection.JOB_TYPE and job.state != "preparing"][:10]}


@router.get("/assets/bulk-protection/{operation_id}")
def get_bulk_protection(operation_id: str, include_outcomes: bool = False, job_service: JobService = Depends(get_job_service)) -> dict:
    return bulk_protection.describe(job_service, operation_id, include_outcomes=include_outcomes)


class UIProtectedSubpathRequest(BaseModel):
    integration_id: str
    parent_selector: str = Field(min_length=1)
    subpath: str = Field(min_length=1, max_length=2048)
    display_name: str = ""
    mode: Literal["full_scan", "monitor"] = "full_scan"
    definition: dict[str, Any] = Field(default_factory=dict)


def _protected_subpath_selector(parent: str, subpath: str, platform: str) -> str:
    from urllib.parse import quote, unquote, urlsplit
    from shared.discovery.filters import normalize_path
    supported = {"gcs", "google_cloud_storage", "s3", "aws_s3", "azure_blob", "azure_blob_storage", "filesystem", "sharepoint", "onedrive"}
    if platform not in supported:
        raise HTTPException(422, "This connector does not support folder/prefix roots")
    if (subpath.startswith("/") or any(c in subpath for c in "*?[]#\\")
            or urlsplit(subpath).scheme):
        raise HTTPException(422, "Enter a literal relative folder/prefix, without wildcards or parent traversal")
    try:
        child = normalize_path(subpath.rstrip("/"))
        normalize_path(unquote(child))
    except ValueError as exc:
        raise HTTPException(422, "Invalid relative folder/prefix") from exc
    if not child:
        raise HTTPException(422, "Enter a nonempty folder/prefix")
    if platform in {"sharepoint", "onedrive"}:
        child = quote(child, safe="/")
    return parent.rstrip("/") + "/" + child


@router.post("/assets/protected-subpath", response_model=ProtectedScopeRecord)
def create_protected_subpath(payload: UIProtectedSubpathRequest,
                             control_plane: ControlPlaneService = Depends(get_control_plane_service)):
    integration = control_plane.get_integration_or_404(payload.integration_id)
    selector = _protected_subpath_selector(payload.parent_selector, payload.subpath, integration.platform)
    if not integration.enabled or not integration.capability_enumerate:
        raise HTTPException(409, "An enabled connector with enumeration support is required")
    if payload.mode == "monitor" and not integration.capability_monitor:
        raise HTTPException(409, "This connector does not support monitoring")
    # Check overlaps before contacting a provider. Creation repeats the invariant
    # check under the control plane's normal mutation path.
    from dsx_connect_v2.control_plane.service import selectors_overlap, normalize_selector
    for scope in control_plane.list_scopes():
        if scope.integration_id == integration.integration_id and scope.scope_type == "path" and selectors_overlap("path", scope.normalized_selector, normalize_selector("path", selector)):
            raise HTTPException(409, f"This subpath overlaps existing asset '{scope.display_name}'. Review that protection first; no protection was changed.")
    from dsx_connect_v2.control_plane.config_models import parse_policy_runtime_config
    try:
        policy = parse_policy_runtime_config(payload.definition)
        from shared.protection.filters import ProtectionFilter
        ProtectionFilter(policy.model_dump(mode="json", exclude_none=True))
    except ValueError as exc:
        raise HTTPException(422, "Invalid protection profile") from exc
    instances = control_plane.list_connector_instances(integration_id=integration.integration_id)
    base_url, connector_name = _connector_asset_endpoint(integration, instances)
    # Metadata only: confirm this connector can serve the selector. An empty
    # object-store prefix is valid and need not contain a folder marker.
    page = _fetch_connector_objects_page(base_url=base_url, connector_name=connector_name,
                                         scope=selector, limit=1, cursor=None, timeout_seconds=5)
    if page is None or page.get("unsupported"):
        raise HTTPException(409, "Connector could not verify this folder/prefix")
    return control_plane.create_scope(ProtectedScopeCreate(
        integration_id=integration.integration_id, scope_type="path", resource_selector=selector,
        display_name=payload.display_name.strip() or selector, mode=payload.mode,
        enabled=True, post_scan_policy=payload.definition))


@router.post("/assets/protected", response_model=ProtectedScopeRecord)
async def create_protected_asset_scope(
    payload: UIProtectedScopeCreateRequest,
    control_plane: ControlPlaneService = Depends(get_control_plane_service),
) -> ProtectedScopeRecord:
    return control_plane.create_scope(payload.to_protected_scope_create())


@router.patch("/scopes/{scope_id}", response_model=ProtectedScopeRecord)
async def update_ui_scope(
    scope_id: str,
    payload: ProtectedScopeUpdate,
    control_plane: ControlPlaneService = Depends(get_control_plane_service),
) -> ProtectedScopeRecord:
    return control_plane.update_scope(scope_id, payload)


@router.post("/scopes/{scope_id}/enabled", response_model=ProtectedScopeRecord)
async def set_ui_scope_enabled(
    scope_id: str,
    payload: UIToggleEnabledRequest,
    control_plane: ControlPlaneService = Depends(get_control_plane_service),
) -> ProtectedScopeRecord:
    return control_plane.update_scope(scope_id, ProtectedScopeUpdate(enabled=payload.enabled))


@router.patch("/scopes/{scope_id}/scanner-binding", response_model=ProtectedScopeRecord)
async def update_ui_scope_scanner_binding(
    scope_id: str,
    payload: UIScannerBindingUpdate,
    control_plane: ControlPlaneService = Depends(get_control_plane_service),
) -> ProtectedScopeRecord:
    scope = control_plane.get_scope_or_404(scope_id)
    policy = dict(scope.post_scan_policy or {})
    scanner = dict(policy.get("scanner") or {})
    if payload.protected_entity is None:
        scanner.pop("protected_entity", None)
    else:
        scanner["protected_entity"] = payload.protected_entity
    if scanner:
        policy["scanner"] = scanner
    else:
        policy.pop("scanner", None)
    return control_plane.update_scope(scope_id, ProtectedScopeUpdate(post_scan_policy=policy))


@router.put("/scopes/{scope_id}/policy", response_model=ProtectedScopeRecord)
async def update_scope_policy(
    scope_id: str,
    payload: UIScopePolicyUpdateRequest,
    control_plane: ControlPlaneService = Depends(get_control_plane_service),
) -> ProtectedScopeRecord:
    return control_plane.update_scope(scope_id, ProtectedScopeUpdate(post_scan_policy=payload.policy))


@router.get("/scopes/{scope_id}/scan-preview")
def preview_scope_scan(
    scope_id: str,
    control_plane: ControlPlaneService = Depends(get_control_plane_service),
) -> dict[str, Any]:
    scope = control_plane.get_scope_or_404(scope_id)
    integration = control_plane.get_integration_or_404(scope.integration_id)
    instances = control_plane.list_connector_instances(integration_id=scope.integration_id)
    base_url, connector_name = _connector_asset_endpoint(integration, instances)
    selection_policy = _connector_selection_policy(scope, integration, instances)
    try:
        page = _fetch_connector_objects_page(
            base_url, connector_name, scope=scope.resource_selector, limit=1000, cursor=None,
            **({"protection_policy": selection_policy} if selection_policy is not None else {}),
        )
    except HTTPException:
        page = None
    if not page or page.get("unsupported") or str(page.get("status") or "success").lower() != "success":
        return {"count": None, "exact": False, "scan_limit": 10000}
    accept, _ = _protection_listing_predicate(scope, integration)
    objects = [item for item in (page.get("objects") or []) if isinstance(item, dict) and accept(item)]
    count = sum(1 for item in objects if isinstance(item, dict) and str(item.get("identity") or "").strip())
    return {
        "count": count,
        "exact": not bool(page.get("next_cursor") or page.get("nextCursor")),
        "scan_limit": 10000,
    }


def _scan_schedule_store(job_service: JobService) -> ScanScheduleStore:
    from dsx_connect_v2.jobs.postgres_repo import PostgresJobRepository

    if not settings.scan_scheduler_enabled:
        raise HTTPException(503, "Scan scheduling is disabled.")
    if not isinstance(job_service.repo, PostgresJobRepository):
        raise HTTPException(503, "Scan schedules require PostgreSQL.")
    return ScanScheduleStore(job_service.repo.db_url)


@router.get("/scopes/{scope_id}/scan-schedule", response_model=ScanSchedule | None)
def get_scan_schedule(
    scope_id: str,
    control_plane: ControlPlaneService = Depends(get_control_plane_service),
    job_service: JobService = Depends(get_job_service),
) -> ScanSchedule | None:
    control_plane.get_scope_or_404(scope_id)
    return _scan_schedule_store(job_service).get(scope_id)


@router.put("/scopes/{scope_id}/scan-schedule", response_model=ScanSchedule)
def save_scan_schedule(
    scope_id: str,
    payload: ScanScheduleSettings,
    control_plane: ControlPlaneService = Depends(get_control_plane_service),
    job_service: JobService = Depends(get_job_service),
) -> ScanSchedule:
    scope = control_plane.get_scope_or_404(scope_id)
    if payload.enabled and not scope.enabled:
        raise HTTPException(409, "Enable protection before enabling a scan schedule.")
    return _scan_schedule_store(job_service).save(scope_id, payload)


def _find_prepared_scan_job(scope, request_id, job_service):
    for job in job_service.list_jobs(integration_id=scope.integration_id, limit=1000):
        if job.scope_id == scope.scope_id and job.payload.get("startRequestId") == request_id:
            return {"request_id": request_id, "scope_id": scope.scope_id, "state": "accepted",
                    "job_id": job.job_id, "job_state": job.state}
    return None


@router.post("/scopes/{scope_id}/scan-start", status_code=202)
async def start_scope_scan_preparation(scope_id: str, payload: UIScopeScanRequest,
    control_plane: ControlPlaneService = Depends(get_control_plane_service),
    job_service: JobService = Depends(get_job_service)):
    import uuid
    from dsx_connect_v2.api.scan_preparations import preparations
    scope = control_plane.get_scope_or_404(scope_id)
    if not scope.enabled:
        raise HTTPException(409, "Scope protection is disabled")
    request_id = payload.client_request_id or str(uuid.uuid4())
    existing = _find_prepared_scan_job(scope, request_id, job_service)
    if existing:
        return existing
    payload = payload.model_copy(update={"client_request_id": request_id})
    async def run(progress, cancelled, before_submit):
        return await submit_scope_scan(scope_id, payload, control_plane, job_service,
            on_page=progress, should_stop=cancelled, before_submit=before_submit)
    return preparations.start(scope_id, request_id, run)


@router.get("/scopes/{scope_id}/scan-start/{request_id}")
def get_scope_scan_preparation(scope_id: str, request_id: str,
    control_plane: ControlPlaneService = Depends(get_control_plane_service),
    job_service: JobService = Depends(get_job_service)):
    from dsx_connect_v2.api.scan_preparations import preparations
    scope = control_plane.get_scope_or_404(scope_id)
    current = preparations.snapshot(scope_id, request_id)
    if current and current["state"] in {"preparing", "submitting", "accepted"}:
        return current
    existing = _find_prepared_scan_job(scope, request_id, job_service)
    return existing or current or {"request_id": request_id, "scope_id": scope_id, "state": "interrupted",
        "message": "Scan preparation was interrupted or did not reach the server. No matching scan job was found; it has not been retried."}


@router.post("/scopes/{scope_id}/scan-start/{request_id}/cancel")
def cancel_scope_scan_preparation(scope_id: str, request_id: str,
    control_plane: ControlPlaneService = Depends(get_control_plane_service)):
    from dsx_connect_v2.api.scan_preparations import preparations
    control_plane.get_scope_or_404(scope_id)
    return preparations.cancel(scope_id, request_id)


@router.post("/scopes/{scope_id}/scan", response_model=BatchJobRecord)
async def scan_scope_selector(
    scope_id: str,
    payload: UIScopeScanRequest | None = None,
    control_plane: ControlPlaneService = Depends(get_control_plane_service),
    job_service: JobService = Depends(get_job_service),
) -> BatchJobRecord:
    return await submit_scope_scan(scope_id, payload or UIScopeScanRequest(), control_plane, job_service)


async def submit_scope_scan(
    scope_id: str,
    request: UIScopeScanRequest,
    control_plane: ControlPlaneService,
    job_service: JobService,
    *,
    idempotency_key: str | None = None,
    on_page=None,
    should_stop=None,
    before_submit=None,
) -> BatchJobRecord:
    with job_service.repo.scope_scan_guard(scope_id):
        scope = control_plane.get_scope_or_404(scope_id)
        if not scope.enabled:
            raise HTTPException(409, "Scope protection is disabled")
        integration = control_plane.get_integration_or_404(scope.integration_id)
        instances = control_plane.list_connector_instances(integration_id=scope.integration_id)
        base_url, connector_name = _connector_asset_endpoint(integration, instances)
        selection_policy = _connector_selection_policy(scope, integration, instances)
        listing_scope = scope.resource_selector
        if request.issue_keys:
            if integration.platform.lower() != "jira":
                raise HTTPException(status_code=400, detail="Issue selection is only supported for Jira")
            listing_scope = f"({listing_scope}) AND (key in ({','.join(request.issue_keys)}))"
        accept, selection = _protection_listing_predicate(scope, integration)
        listed_objects, listing_supported, listing_pages = await run_in_threadpool(_fetch_connector_object_listing,
            base_url,
            connector_name,
            scope=listing_scope,
            max_items=request.limit,
            **({"on_page": on_page, "should_stop": should_stop} if on_page is not None else {}),
            accept=accept,
            **({"protection_policy": selection_policy} if selection_policy is not None else {}),
        )
        if selection.has_rules and not listing_supported:
            raise HTTPException(409, "Protection filters require connector object listing with relative file paths.")
        if request.issue_keys and (not listing_supported or not listed_objects):
            raise HTTPException(status_code=400, detail="No eligible attachments on those issues within this protected scope and demo allowlist")
        preview_items: list[str] = []
        if not listed_objects and not listing_supported:
            preview_items = await run_in_threadpool(_fetch_connector_preview, base_url, connector_name, limit=request.limit)
        if listed_objects:
            object_identities = [str(item.get("identity") or "").strip() for item in listed_objects]
            object_identities = [item for item in object_identities if item]
        elif preview_items:
            object_identities = preview_items
        elif listing_supported:
            object_identities = []
        else:
            object_identities = [request.path or scope.resource_selector]
        items = []
        for index, object_identity in enumerate(object_identities):
            payload_item = {
                "readerStrategy": request.reader_strategy,
                **request.payload,
            }
            if listed_objects:
                listed = listed_objects[index]
                payload_item["path"] = str(listed.get("location") or "").strip() or _scope_relative_object_path(
                    scope.resource_selector,
                    object_identity,
                )
                metadata = listed.get("metadata") or {}
                if metadata.get("issue_key") and metadata.get("filename"):
                    payload_item["protectionPath"] = metadata["issue_key"] + "/" + metadata["filename"]
                if listed.get("size_in_bytes") is not None:
                    payload_item["sizeInBytes"] = listed.get("size_in_bytes")
                filename = listed.get("display_name") or (listed.get("metadata") or {}).get("filename")
                if filename:
                    payload_item["metainfo"] = str(filename)
                    payload_item["attribution"] = {
                        **(payload_item.get("attribution") or {}), "file_name": str(filename),
                    }
            elif preview_items:
                payload_item["path"] = _scope_relative_object_path(scope.resource_selector, object_identity)
            else:
                payload_item["path"] = object_identity
            items.append({"object_identity": object_identity, "payload": payload_item})
        enumeration_mode = "connector_object_listing" if listing_supported else "connector_preview" if preview_items else "selector_only"
        if before_submit:
            before_submit()
        return await job_service.submit_batch_job(
            BatchJobSubmitRequest(
                job_type="scan.batch",
                integration_id=scope.integration_id,
                scope_id=scope.scope_id,
                idempotency_key=idempotency_key,
                payload={
                    "source": "scheduled_scope_scan" if idempotency_key else "ui_scope_scan",
                    **({"deferPublish": True} if request.payload.get("deferPublish") is True else {}),
                    "scopeSelector": scope.resource_selector,
                    "startRequestId": request.client_request_id,
                    "enumerationMode": enumeration_mode,
                    "filterExecution": "connector" if selection_policy is not None else "control_plane",
                    "itemCount": len(items),
                    "enumerationLimit": request.limit,
                    "enumerationPages": listing_pages if listing_supported else 0,
                    "enumerationComplete": (len(items) < request.limit) if listing_supported else None,
                },
                items=items,
            )
        )
