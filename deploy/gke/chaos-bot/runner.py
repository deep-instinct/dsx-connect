#!/usr/bin/env python3
"""Chaos/reliability bot for dsx-connect-perf.

Runs failure-injection scenarios against the live perf environment and
verifies recovery using dsx-insights as the oracle. Emits one structured
"[chaos-result] {...}" JSON line per scenario to stdout (kubectl logs).

Scenarios (CHAOS_SCENARIOS env, comma-separated; default all):
  orphan_job      submit a batch and never poll progress; the reconciler
                  sweep must still drive it to a terminal state.
  scan_worker_kill delete a scan-worker pod mid-job; job must still complete.
  connector_bounce delete the GCS connector pod mid-job; proxy reads must
                  recover (items may legitimately fail — reported honestly).
  rabbitmq_bounce  restart RabbitMQ mid-job (opt-in; most disruptive).

Requires a ServiceAccount with pods get/list/delete in this namespace
(see rbac.yaml) mounted at /var/run/secrets/kubernetes.io/serviceaccount.
"""
import json
import os
import ssl
import sys
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone

API = os.environ.get("BENCH_API_URL", "http://dsx-connect-api:8091/api/v1")
INSIGHTS = os.environ.get("BENCH_INSIGHTS_URL", "http://dsx-connect-insights:8095")
INSIGHTS_TOKEN = os.environ.get("DSX_INSIGHTS__AUTH_TOKEN", "")
MANIFEST_PATH = os.environ.get("BENCH_MANIFEST", "/bench/manifest.json")
NS = os.environ.get("CHAOS_NAMESPACE", "dsx-connect-perf")
SA_DIR = "/var/run/secrets/kubernetes.io/serviceaccount"
K8S = "https://kubernetes.default.svc"

SCENARIOS = [s.strip() for s in os.environ.get(
    "CHAOS_SCENARIOS", "orphan_job,scan_worker_kill,connector_bounce").split(",") if s.strip()]

_pods_cache = {}


def http(method, url, body=None, headers=None, timeout=60, verify=True):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json",
                                          **(headers or {})})
    ctx = None if verify else ssl._create_unverified_context()
    return json.load(urllib.request.urlopen(req, timeout=timeout, context=ctx))


def api(method, path, body=None, timeout=60):
    return http(method, API + path, body, timeout=timeout)


def insights(path, timeout=30):
    return http("GET", INSIGHTS + path, headers={
        "Authorization": f"Bearer {INSIGHTS_TOKEN}"}, timeout=timeout)


def k8s(method, path, body=None, timeout=30):
    token = open(f"{SA_DIR}/token").read().strip()
    ctx = ssl.create_default_context(cafile=f"{SA_DIR}/ca.crt")
    req = urllib.request.Request(K8S + path, data=json.dumps(body).encode() if body else None,
                                 method=method,
                                 headers={"Authorization": f"Bearer {token}",
                                          "Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=timeout, context=ctx))


def list_pods(prefix):
    if prefix not in _pods_cache or time.time() - _pods_cache[prefix][0] > 5:
        data = k8s("GET", f"/api/v1/namespaces/{NS}/pods")
        _pods_cache[prefix] = (time.time(), [
            p for p in data.get("items", [])
            if p["metadata"]["name"].startswith(prefix)
            and not p["metadata"].get("deletionTimestamp")])
    return _pods_cache[prefix][1]


def pod_phase(pod):
    return pod.get("status", {}).get("phase", "?")


def delete_one_pod(prefix):
    pods = [p for p in list_pods(prefix) if pod_phase(p) == "Running"]
    if not pods:
        return None
    name = pods[0]["metadata"]["name"]
    k8s("DELETE", f"/api/v1/namespaces/{NS}/pods/{name}", timeout=15)
    _pods_cache.clear()
    return name


def wait_pods_ready(prefix, expected, timeout=300):
    t0 = time.time()
    while time.time() - t0 < timeout:
        running = [p for p in list_pods(prefix) if pod_phase(p) == "Running"]
        ready = [p for p in running
                 if all(c.get("ready") for c in p.get("status", {}).get("containerStatuses", []))]
        if len(ready) >= expected:
            return True, len(ready)
        time.sleep(5)
    return False, len(ready)


def submit_batch(manifest, n_items, tag):
    body = {
        "integration_id": manifest["integration_id"],
        "recovery_mode": manifest.get("recovery_mode", "batch"),
        "idempotency_key": f"chaos-{tag}-{int(time.time())}",
        "payload": manifest["payload"],
        "items": manifest["items"][:n_items],
    }
    resp = api("POST", "/execution/jobs/batch", body, timeout=120)
    job = resp.get("job", resp)
    return job["job_id"], job.get("created_at")


def job_state(job_id):
    try:
        return api("GET", f"/execution/jobs/{job_id}/progress", timeout=30)
    except Exception:
        return {}


def wait_terminal(job_id, timeout=900, on_progress=None):
    t0 = time.time()
    while time.time() - t0 < timeout:
        p = job_state(job_id)
        if on_progress:
            on_progress(p)
        if p.get("state") in ("completed", "failed", "cancelled"):
            return p
        time.sleep(5)
    return job_state(job_id)


def insights_detail(job_id):
    try:
        d = insights(f"/insights/jobs/{job_id}")
        return d.get("facts", d)
    except Exception as exc:
        return {"error": str(exc)[:200]}


def emit(result):
    print("[chaos-result] " + json.dumps(result, sort_keys=True), flush=True)


def scenario_orphan_job(manifest):
    t0 = time.time()
    job_id, created = submit_batch(manifest, 10, "orphan")
    # Deliberately never call /progress — the reconciler must finish it.
    deadline = t0 + 240
    state = None
    while time.time() < deadline:
        time.sleep(10)
        facts = insights_detail(job_id)
        state = facts.get("state")
        if state in ("completed", "failed", "cancelled"):
            break
    lag = round(time.time() - t0, 1)
    emit({
        "scenario": "orphan_job", "job_id": job_id,
        "passed": state == "completed",
        "final_state": state, "seconds_to_terminal_via_insights": lag,
        "pipeline_seconds": facts.get("pipeline_seconds"),
        "item_states": facts.get("item_states"),
    })
    return state == "completed"


def scenario_scan_worker_kill(manifest):
    n = min(500, len(manifest["items"]))
    baseline_pods = len([p for p in list_pods("dsx-connect-scan-") if pod_phase(p) == "Running"])
    job_id, _ = submit_batch(manifest, n, "scankill")
    killed = {"done": False, "name": None}

    def maybe_kill(p):
        if not killed["done"] and (p.get("percent_complete") or 0) >= 50:
            killed["name"] = delete_one_pod("dsx-connect-scan-")
            killed["done"] = True

    final = wait_terminal(job_id, timeout=900, on_progress=maybe_kill)
    if killed["name"]:
        ok, ready = wait_pods_ready("dsx-connect-scan-", baseline_pods, timeout=300)
    else:
        ok, ready = False, baseline_pods
    facts = insights_detail(job_id)
    emit({
        "scenario": "scan_worker_kill", "job_id": job_id,
        "passed": final.get("state") == "completed",
        "killed_pod": killed["name"], "pods_recovered": ok, "ready_after": ready,
        "final_state": final.get("state"),
        "pipeline_seconds": facts.get("pipeline_seconds"),
        "files_per_second": facts.get("files_per_second"),
        "item_states": facts.get("item_states"),
    })
    return final.get("state") == "completed"


def scenario_connector_bounce(manifest):
    n = min(500, len(manifest["items"]))
    job_id, _ = submit_batch(manifest, n, "connbounce")
    bounced = {"done": False, "name": None}

    def maybe_bounce(p):
        if not bounced["done"] and (p.get("percent_complete") or 0) >= 50:
            bounced["name"] = delete_one_pod("gcs-google-cloud-storage-connector-")
            bounced["done"] = True

    final = wait_terminal(job_id, timeout=900, on_progress=maybe_bounce)
    if bounced["name"]:
        wait_pods_ready("gcs-google-cloud-storage-connector-", 1, timeout=300)
    facts = insights_detail(job_id)
    item_states = facts.get("item_states") or {}
    failed = sum(v for k, v in item_states.items() if k not in ("completed", "publish_pending"))
    emit({
        "scenario": "connector_bounce", "job_id": job_id,
        "passed": final.get("state") == "completed" and failed == 0,
        "bounced_pod": bounced["name"], "final_state": final.get("state"),
        "pipeline_seconds": facts.get("pipeline_seconds"),
        "item_states": item_states, "non_completed_items": failed,
    })
    return final.get("state") == "completed" and failed == 0


def scenario_rabbitmq_bounce(manifest):
    job_id, _ = submit_batch(manifest, 100, "mqbounce")
    # Restart the RabbitMQ pod mid-job.
    name = delete_one_pod("dsx-connect-rabbitmq-")
    final = wait_terminal(job_id, timeout=900)
    facts = insights_detail(job_id)
    emit({
        "scenario": "rabbitmq_bounce", "job_id": job_id,
        "passed": final.get("state") == "completed",
        "restarted_pod": name, "final_state": final.get("state"),
        "pipeline_seconds": facts.get("pipeline_seconds"),
        "item_states": facts.get("item_states"),
    })
    return final.get("state") == "completed"


def main():
    manifest = json.load(open(MANIFEST_PATH))
    print(f"[chaos] scenarios={SCENARIOS} manifest_items={len(manifest['items'])}", flush=True)
    runners = {
        "orphan_job": scenario_orphan_job,
        "scan_worker_kill": scenario_scan_worker_kill,
        "connector_bounce": scenario_connector_bounce,
        "rabbitmq_bounce": scenario_rabbitmq_bounce,
    }
    results = {}
    for name in SCENARIOS:
        fn = runners.get(name)
        if fn is None:
            print(f"[chaos] unknown scenario {name}, skipping", flush=True)
            continue
        try:
            results[name] = bool(fn(manifest))
        except Exception as exc:
            results[name] = False
            emit({"scenario": name, "passed": False, "error": str(exc)[:300]})
        time.sleep(15)  # let queues settle between scenarios
    summary = {"passed": sum(results.values()), "total": len(results), "results": results}
    print("[chaos-summary] " + json.dumps(summary, sort_keys=True), flush=True)
    sys.exit(0 if all(results.values()) else 1)


if __name__ == "__main__":
    main()
