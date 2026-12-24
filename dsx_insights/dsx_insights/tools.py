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
            "Aggregates are per-UTC-day; for sub-day/run-level throughput use recent_jobs or job_detail.",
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


RECENT_JOBS_SQL = """
SELECT j.job_id, j.job_type, j.state, j.integration_id, j.scope_id,
       j.created_at, j.updated_at, j.completed_at,
       j.payload_json->>'source' AS source,
       j.payload_json->>'enumerationMode' AS enumeration_mode,
       count(i.job_item_id) AS items,
       count(i.job_item_id) FILTER (WHERE i.state = 'completed') AS completed_items,
       count(i.job_item_id) FILTER (WHERE i.state = 'failed') AS failed_items,
       count(i.job_item_id) FILTER (WHERE i.state = 'cancelled') AS cancelled_items,
       max(i.completed_at) AS last_item_completed_at,
       EXTRACT(EPOCH FROM (max(i.completed_at) - j.created_at)) AS pipeline_seconds
FROM cp_jobs j
LEFT JOIN cp_job_items i ON i.job_id = j.job_id
WHERE j.created_at >= %(start)s
GROUP BY j.job_id
ORDER BY j.created_at DESC
LIMIT %(limit)s
"""

JOB_HEADER_SQL = """
SELECT j.job_id, j.job_type, j.state, j.integration_id, j.scope_id,
       j.created_at, j.updated_at, j.completed_at,
       j.payload_json AS payload
FROM cp_jobs j
WHERE j.job_id = %(job_id)s
"""

JOB_ITEM_STATS_SQL = """
SELECT i.state,
       i.scan_stage_json#>>'{result,verdict}' AS verdict,
       i.scan_stage_json#>>'{result,file_info,file_type}' AS file_type,
       (i.scan_stage_json#>>'{metadata,dsxaElapsedMs}')::numeric AS dsxa_ms,
       (i.scan_stage_json#>>'{metadata,streamReadElapsedMs}')::numeric AS stream_read_ms,
       (i.scan_stage_json#>>'{metadata,scannerResponseWaitElapsedMs}')::numeric AS scanner_wait_ms,
       (i.scan_stage_json#>>'{metadata,scannerEngineElapsedMs}')::numeric AS engine_ms,
       (i.scan_stage_json#>>'{metadata,requestElapsedMs}')::numeric AS request_ms,
       (i.scan_stage_json#>>'{metadata,workerElapsedMs}')::numeric AS worker_ms
FROM cp_job_items i
WHERE i.job_id = %(job_id)s
"""

_LATENCY_FIELDS = ("dsxa_ms", "stream_read_ms", "scanner_wait_ms", "engine_ms", "request_ms", "worker_ms")
_MAX_DETAIL_ITEMS = 50_000


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))
    return round(ordered[idx], 3)


def _ms_stats(rows: list[dict[str, Any]], field: str) -> dict[str, Any] | None:
    vals = [float(r[field]) for r in rows if r.get(field) is not None]
    if not vals:
        return None
    return {
        "count": len(vals),
        "avg_ms": round(sum(vals) / len(vals), 3),
        "p50_ms": _pct(vals, 0.50),
        "p95_ms": _pct(vals, 0.95),
    }


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def recent_jobs(hours: int = 24, limit: int = 20) -> dict[str, Any]:
    """Recent batch jobs with per-job pipeline timing and item state counts."""
    start, _ = _window(0)
    start = start - timedelta(hours=hours)
    try:
        rows = db.fetch_all(RECENT_JOBS_SQL, {"start": start, "limit": min(limit, 100)})
    except Exception as exc:  # noqa: BLE001
        return _envelope("postgres:cp_jobs+cp_job_items", {"hours": hours}, {}, [f"query failed: {exc}"])
    jobs = []
    for r in rows:
        jobs.append({
            "job_id": r["job_id"],
            "job_type": r["job_type"],
            "state": r["state"],
            "integration_id": r["integration_id"],
            "scope_id": r["scope_id"],
            "source": r["source"],
            "enumeration_mode": r["enumeration_mode"],
            "created_at": _iso(r["created_at"]),
            "completed_at": _iso(r["completed_at"]),
            "items": r["items"],
            "completed_items": r["completed_items"],
            "failed_items": r["failed_items"],
            "cancelled_items": r["cancelled_items"],
            "pipeline_seconds": round(float(r["pipeline_seconds"]), 3) if r["pipeline_seconds"] is not None else None,
            "files_per_second": (
                round(r["completed_items"] / float(r["pipeline_seconds"]), 3)
                if r["pipeline_seconds"] and r["completed_items"]
                else None
            ),
        })
    return _envelope(
        "postgres:cp_jobs+cp_job_items",
        {"hours": hours},
        {"jobs": jobs, "count": len(jobs)},
        [
            "pipeline_seconds = max(item.completed_at) - job.created_at; excludes enumeration "
            "time before job creation and parent-job status refresh lag.",
        ],
    )


def job_detail(job_id: str) -> dict[str, Any]:
    """Per-job evidence: item states, verdicts, and stage latency distributions."""
    try:
        header = db.fetch_all(JOB_HEADER_SQL, {"job_id": job_id})
    except Exception as exc:  # noqa: BLE001
        return _envelope("postgres:cp_jobs", {"job_id": job_id}, {}, [f"query failed: {exc}"])
    if not header:
        return _envelope("postgres:cp_jobs", {"job_id": job_id}, {}, ["job not found"])
    job = header[0]
    try:
        items = db.fetch_all(JOB_ITEM_STATS_SQL, {"job_id": job_id})
    except Exception as exc:  # noqa: BLE001
        return _envelope("postgres:cp_job_items", {"job_id": job_id}, {}, [f"item query failed: {exc}"])

    gaps: list[str] = []
    if len(items) > _MAX_DETAIL_ITEMS:
        items = items[:_MAX_DETAIL_ITEMS]
        gaps.append(f"latency/verdict stats computed over first {_MAX_DETAIL_ITEMS} items only")

    state_counts: dict[str, int] = {}
    verdicts: dict[str, int] = {}
    file_types: dict[str, int] = {}
    for r in items:
        state_counts[r["state"]] = state_counts.get(r["state"], 0) + 1
        if r.get("verdict"):
            verdicts[r["verdict"]] = verdicts.get(r["verdict"], 0) + 1
        if r.get("file_type"):
            file_types[r["file_type"]] = file_types.get(r["file_type"], 0) + 1

    payload = job.get("payload") or {}
    last_item_completed = None
    pipeline_seconds = None
    try:
        ts = db.fetch_all(
            "SELECT max(completed_at) AS last_completed, EXTRACT(EPOCH FROM (max(completed_at) - %(created)s)) AS pipeline "
            "FROM cp_job_items WHERE job_id = %(job_id)s",
            {"job_id": job_id, "created": job["created_at"]},
        )[0]
        last_item_completed = _iso(ts["last_completed"])
        pipeline_seconds = round(float(ts["pipeline"]), 3) if ts["pipeline"] is not None else None
    except Exception as exc:  # noqa: BLE001
        gaps.append(f"pipeline timing unavailable: {exc}")

    latency = {f: stats for f in _LATENCY_FIELDS if (stats := _ms_stats(items, f))}
    facts = {
        "job_id": job_id,
        "job_type": job["job_type"],
        "state": job["state"],
        "integration_id": job["integration_id"],
        "scope_id": job["scope_id"],
        "source": payload.get("source"),
        "enumeration_mode": payload.get("enumerationMode"),
        "created_at": _iso(job["created_at"]),
        "job_completed_at": _iso(job["completed_at"]),
        "last_item_completed_at": last_item_completed,
        "pipeline_seconds": pipeline_seconds,
        "items_total": len(items),
        "item_states": state_counts,
        "verdicts": verdicts,
        "file_types": file_types,
        "latency_ms": latency,
    }
    if not latency:
        gaps.append("no per-item stage timings persisted for this job (items may predate metadata capture)")
    return _envelope("postgres:cp_jobs+cp_job_items", {"job_id": job_id}, facts, gaps)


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
            "Job-level detail is on-demand (recent_jobs/job_detail); there is no persisted sub-day throughput timeseries.",
            "Per-day latency percentiles are computed during aggregation but not persisted; per-job percentiles are computed on demand from item stage metadata.",
            "Pod restart/OOM history depends on Kubernetes event retention (~1h default).",
            "Connector-side metrics (enumeration rate, read_file latency) are not collected here.",
        ],
    )
