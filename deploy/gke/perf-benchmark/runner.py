#!/usr/bin/env python3
"""Perf benchmark runner for dsx-connect-perf.

Submits the fixed 1000-file GCS batch manifest (proxy reader, deferPublish),
polls to completion, then pulls pipeline_seconds / latency percentiles from
the dsx-insights REST API and prints one structured JSON result line to
stdout (visible via `kubectl logs`).

Runs inside the cluster as a CronJob/Job — no port-forwards required.
"""
import json
import os
import sys
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone

API = os.environ.get("BENCH_API_URL", "http://dsx-connect-api:8091/api/v1")
INSIGHTS = os.environ.get("BENCH_INSIGHTS_URL", "http://dsx-connect-insights:8095")
INSIGHTS_TOKEN = os.environ.get("DSX_INSIGHTS__AUTH_TOKEN", "")
MANIFEST_PATH = os.environ.get("BENCH_MANIFEST", "/bench/manifest.json")
POLL_SECONDS = float(os.environ.get("BENCH_POLL_SECONDS", "15"))
TIMEOUT_SECONDS = float(os.environ.get("BENCH_TIMEOUT_SECONDS", "1800"))


def _req(method, url, body=None, headers=None, timeout=120):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json",
                                          **(headers or {})})
    return json.load(urllib.request.urlopen(req, timeout=timeout))


def post(path, body):
    return _req("POST", API + path, body)


def get(path, base=None, headers=None):
    return _req("GET", (base or API) + path, headers=headers)


def main():
    manifest = json.load(open(MANIFEST_PATH))
    run_id = f"cron-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    body = {
        "integration_id": manifest["integration_id"],
        "recovery_mode": manifest.get("recovery_mode", "batch"),
        "idempotency_key": run_id,
        "payload": manifest["payload"],
        "items": manifest["items"],
    }
    resp = post("/execution/jobs/batch", body)
    job = resp.get("job", resp)
    job_id = job["job_id"]
    print(f"[bench] submitted job_id={job_id} run_id={run_id} items={len(body['items'])}", flush=True)

    state, progress = None, {}
    t0 = time.time()
    while time.time() - t0 < TIMEOUT_SECONDS:
        progress = get(f"/execution/jobs/{job_id}/progress")
        state = progress.get("state")
        if state in ("completed", "failed", "cancelled"):
            break
        time.sleep(POLL_SECONDS)
    else:
        print(f"[bench] TIMEOUT after {TIMEOUT_SECONDS}s state={state}", flush=True)

    result = {
        "run_id": run_id,
        "job_id": job_id,
        "state": state,
        "elapsed_seconds": progress.get("elapsed_seconds"),
        "percent_complete": progress.get("percent_complete"),
    }

    # Enrich from dsx-insights if reachable (pipeline_seconds, latency p50/p95).
    try:
        detail = get(f"/insights/jobs/{job_id}", base=INSIGHTS,
                     headers={"Authorization": f"Bearer {INSIGHTS_TOKEN}"})
        facts = detail.get("facts", detail)
        result["pipeline_seconds"] = facts.get("pipeline_seconds")
        result["items_total"] = facts.get("items_total")
        result["item_states"] = facts.get("item_states")
        result["latency_ms"] = {
            k: {"p50": v.get("p50_ms"), "p95": v.get("p95_ms"), "avg": v.get("avg_ms")}
            for k, v in (facts.get("latency_ms") or {}).items()
        }
        ps = facts.get("pipeline_seconds")
        if ps:
            result["files_per_second"] = round(
                (facts.get("items_total") or len(body["items"])) / ps, 2)
    except Exception as exc:  # insights is best-effort enrichment
        result["insights_error"] = str(exc)[:200]

    print("[bench-result] " + json.dumps(result, sort_keys=True), flush=True)
    sys.exit(0 if state == "completed" else 1)


if __name__ == "__main__":
    main()
