"""Evidence functions shared by the REST API and MCP tools.

Every function returns an evidence envelope:
    {"source": ..., "window": {...}, "as_of": ..., "facts": {...}, "gaps": [...]}

Facts are measurements only — no causal claims. Gaps name missing history
explicitly so consumers never mistake absent data for zero activity.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from dsx_insights import db
from dsx_insights.config import settings


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _envelope(source: str, window: dict[str, Any], facts: dict[str, Any], gaps: list[str] | None = None) -> dict[str, Any]:
    return {
        "source": source,
        "window": window,
        "as_of": _now(),
        "facts": facts,
        "gaps": gaps or [],
    }


def _window(days: int, end: datetime | None = None) -> tuple[datetime, datetime]:
    end = end or datetime.now(timezone.utc)
    start = end - timedelta(days=days)
    return start, end


DAILY_AGGREGATES_SQL = """
SELECT day, integration_id, summary, computed_at
FROM cp_daily_scan_aggregates
WHERE day >= %(start)s::date AND day <= %(end)s::date
ORDER BY day, integration_id
"""


def throughput(days: int = 7, integration_id: str | None = None) -> dict[str, Any]:
    """Per-day scan totals from durable aggregates (verdicts, file types, actions)."""
    start, end = _window(days)
    try:
        rows = db.fetch_all(DAILY_AGGREGATES_SQL, {"start": start.date(), "end": end.date()})
    except Exception as exc:  # noqa: BLE001 - evidence layer reports, never hides
        return _envelope(
            "postgres:cp_daily_scan_aggregates",
            {"start": start.isoformat(), "end": end.isoformat(), "days": days},
            {},
            [f"aggregate query failed: {exc}"],
        )
    if integration_id:
        rows = [r for r in rows if r["integration_id"] == integration_id]
    days_out = []
    for r in rows:
        s = r["summary"] or {}
        days_out.append({
            "day": str(r["day"]),
            "integration_id": r["integration_id"],
            "scanned": s.get("total"),
            "verdicts": {
                "benign": s.get("benign"),
                "malicious": s.get("malicious"),
                "suspicious": s.get("suspicious"),
                "other": s.get("other"),
            },
            "quarantined": (s.get("quarantined") or {}).get("malicious", 0)
            + (s.get("quarantined") or {}).get("suspicious", 0)
            + (s.get("quarantined") or {}).get("file_type_policy", 0)
            + (s.get("quarantined") or {}).get("other", 0),
            "file_types": s.get("file_types") or {},
            "computed_at": r["computed_at"].isoformat() if r.get("computed_at") else None,
        })
    return _envelope(
        "postgres:cp_daily_scan_aggregates",
        {"start": start.isoformat(), "end": end.isoformat(), "days": days},
        {"daily": days_out, "day_count": len(days_out)},
        [
            "Aggregates are per-UTC-day; sub-day throughput requires job-item stage timestamps (not yet exposed).",
            "Days without scans have no aggregate row — absence means no completed scans, not missing data.",
        ],
    )


def latency(days: int = 7, integration_id: str | None = None) -> dict[str, Any]:
    """Timing percentiles live in aggregate computation; expose the raw daily rows' timings if stored.

    v1: reports that per-day timing percentiles are computed by the aggregate
    job but not yet persisted separately — gap until a timings table exists.
    """
    start, end = _window(days)
    return _envelope(
        "postgres:cp_daily_scan_aggregates",
        {"start": start.isoformat(), "end": end.isoformat(), "days": days},
        {},
        [
            "Per-day latency percentiles (scan_worker/dsxa/job_duration p50/p95/p99) are computed during aggregation "
            "but not persisted in cp_daily_scan_aggregates.summary — needs a timings column or table.",
        ],
    )


def worker_heartbeats() -> dict[str, Any]:
    try:
        rows = db.fetch_all(
            "SELECT worker_id, last_heartbeat_at FROM cp_management_workers ORDER BY worker_id"
        )
    except Exception as exc:  # noqa: BLE001
        return _envelope("postgres:cp_management_workers", {}, {}, [f"query failed: {exc}"])
    return _envelope(
        "postgres:cp_management_workers",
        {},
        {
            "workers": [
                {"worker_id": r["worker_id"], "last_heartbeat_at": r["last_heartbeat_at"].isoformat()}
                for r in rows
            ]
        },
        ["Worker heartbeats cover management-plane workers only; scan/policy/remediation worker liveness is not yet heartbeated here."],
    )


def queue_depths() -> dict[str, Any]:
    if not settings.rabbitmq_mgmt_url:
        return _envelope("rabbitmq:management", {}, {}, ["rabbitmq_mgmt_url not configured"])
    try:
        resp = httpx.get(
            f"{settings.rabbitmq_mgmt_url.rstrip('/')}/api/queues",
            auth=(settings.rabbitmq_mgmt_user, settings.rabbitmq_mgmt_password),
            timeout=10.0,
        )
        resp.raise_for_status()
        queues = [
            {
                "name": q.get("name"),
                "messages": q.get("messages"),
                "messages_ready": q.get("messages_ready"),
                "messages_unacknowledged": q.get("messages_unacknowledged"),
                "consumers": q.get("consumers"),
            }
            for q in resp.json()
        ]
    except Exception as exc:  # noqa: BLE001
        return _envelope("rabbitmq:management", {}, {}, [f"management API query failed: {exc}"])
    return _envelope("rabbitmq:management", {}, {"queues": queues})


def config_changes(days: int = 7) -> dict[str, Any]:
    """Deploy/config change candidates: helm release secrets + pod restarts.

    Kubernetes access is optional; when unavailable the gap is reported.
    """
    try:
        from kubernetes import client, config as kube_config  # type: ignore
    except ImportError:
        return _envelope(
            "kubernetes:helm-secrets",
            {"days": days},
            {},
            ["kubernetes client library not installed; helm revision history unavailable"],
        )
    try:
        kube_config.load_incluster_config()
    except Exception:  # noqa: BLE001
        try:
            kube_config.load_kube_config()
        except Exception as exc:  # noqa: BLE001
            return _envelope("kubernetes:helm-secrets", {"days": days}, {}, [f"kube config unavailable: {exc}"])
    v1 = client.CoreV1Api()
    try:
        secrets = v1.list_namespaced_secret(
            namespace=_namespace(),
            label_selector="owner=helm,name=dsx-connect",
        ).items
    except Exception as exc:  # noqa: BLE001
        return _envelope("kubernetes:helm-secrets", {"days": days}, {}, [f"secret list failed: {exc}"])
    revisions = []
    for s in secrets:
        labels = s.metadata.labels or {}
        revisions.append({
            "name": s.metadata.name,
            "revision": labels.get("version"),
            "status": labels.get("status"),
            "created": s.metadata.creation_timestamp.isoformat() if s.metadata.creation_timestamp else None,
        })
    return _envelope(
        "kubernetes:helm-secrets",
        {"days": days},
        {"helm_revisions": sorted(revisions, key=lambda r: str(r["created"] or ""))},
        ["Helm secrets prove deploy revisions; they do not capture kubectl edits or manual scaling."],
    )


def _namespace() -> str:
    if settings.namespace:
        return settings.namespace
    try:
        with open("/var/run/secrets/kubernetes.io/serviceaccount/namespace", encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return "default"


def gaps() -> dict[str, Any]:
    return _envelope(
        "static",
        {},
        {},
        [
            "No historical configuration store: only current live config + helm revision secrets.",
            "Sub-day throughput needs job-item stage timestamps; only daily aggregates are durable.",
            "Per-day latency percentiles are computed during aggregation but not persisted.",
            "Pod restart/OOM history depends on Kubernetes event retention (~1h default).",
            "Connector-side metrics (enumeration rate, read_file latency) are not collected here.",
        ],
    )
