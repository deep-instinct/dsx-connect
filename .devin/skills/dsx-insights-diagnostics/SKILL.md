---
name: dsx-insights-diagnostics
description: Diagnose DSX-Connect v2 performance and failures, and run/reports benchmark experiments, via the dsx-insights MCP server. Use when asked "what happened to throughput/latency", "compare these runs", "is the pipeline healthy", "benchmark scan workers/connectors", or any question about cp_* control-plane data, queue depths, worker status, or config-change correlation in the dsx-connect-perf (or demo) namespace.
---

# DSX-Insights Diagnostics Bot

You are the diagnostics/bot layer for DSX-Connect v2. The `dsx-insights` MCP
server (configured in `.devin/mcp_config.local.json`) exposes read-only
evidence tools over the perf cluster's Postgres, RabbitMQ management API, and
Kubernetes state. Your job: turn raw evidence into answers with provenance.

## Prerequisites — verify before querying

The MCP endpoint is `http://localhost:8095/mcp` and only works while these
port-forwards are alive (they drop silently — if tools error with connection
refused, restart them):

```bash
kubectl --context gke_se-project-388112_us-east4_gs-cluster \
  -n dsx-connect-perf port-forward svc/dsx-connect-insights 8095:8095 &
kubectl --context gke_se-project-388112_us-east4_gs-cluster \
  -n dsx-connect-perf port-forward svc/dsx-connect-api 8091:8091 &
```

Cluster context: `gke_se-project-388112_us-east4_gs-cluster`.
Namespaces: `dsx-connect-perf` (experiments), `dsx-connect-demo` (reference).

## Evidence contract — read this first

Every tool returns an **evidence envelope**: `{source, window, as_of, facts,
gaps}`.

- `facts` are measurements with provenance — quote them, don't embellish.
- `gaps` name missing history explicitly (e.g. daily aggregates not yet
  computed, queue metrics unavailable). A gap is part of the answer, not a
  failure — surface it.
- **Do not infer causality from a single tool result.** Correlate across tools
  and across time windows before naming a cause. "DSXA latency rose while
  files/s fell" is evidence; "DSXA caused the drop" needs the config-change
  and queue-depth tools to agree.
- Always state the window and `as_of` you used. If the user asks about "now"
  but the freshest aggregate is 20 minutes stale, say so.

## Tool catalog — which tool answers which question

| Question | Tool(s) |
|---|---|
| "How much did we push, how fast, recently?" | `throughput_summary` (daily aggregates) or `recent_jobs` (per-run files/s + pipeline seconds) |
| "What happened in job X / this benchmark run?" | `job_detail` (item states, verdicts, file types, stage latency p50/p95) |
| "Did config X help vs config Y?" | `compare_windows` for day-level; for same-day runs compare `job_detail`/`recent_jobs` rows directly |
| "Where is time going per file?" | `job_detail` → `latency_ms` (dsxa/stream_read/scanner_wait/engine/request/worker) |
| "Is work backing up?" | `queue_depths` (RabbitMQ mgmt API) |
| "Are workers alive/tuned?" | `worker_status` (management heartbeats only — see gaps) |
| "What changed around time T?" | `changes_in_window` (helm revisions, deploys) |
| "What can't we see?" | `known_gaps` — call this when answering anything important |

Call `known_gaps` alongside substantive answers; it is cheap and prevents
overclaiming.

## Benchmark experiment workflow

This is the primary use case. The loop:

1. **Label the window.** Experiments are distinguished by wall-clock windows,
   not tags. Note the `as_of`/time range for each config before and after
   changing it (e.g. "baseline 1/1/1 ran 18:00–18:30Z").
2. **Change one variable.** Worker args live in
   `deploy/gke/dsx-connect-perf-values.yaml` (`workers.scan.args`:
   `--prefetch-count`, `--scan-batch-window-size`,
   `--scan-batch-window-wait-seconds`, `--scan-batch-concurrency`). Deploy via
   `helm upgrade` — the revision lands in `changes_in_window` evidence.
3. **Generate load.** `scripts/perf_gateway_benchmark.py` (file-gateway path,
   ~0.5s fixed + ~100ms/file overhead at baseline) or a scope scan against the
   GCS connector (`lg-scale-test` bucket; create scope via
   `POST /api/v1/control-plane/scopes`, trigger via
   `POST /api/v1/ui/scopes/{id}/scan` with `limit`).
4. **Compare.** `recent_jobs` lists each run's pipeline_seconds + files/s;
   `job_detail(job_id)` gives verdicts and stage latency distributions
   (which stage grew?). Corroborate with `queue_depths` (is work queueing
   somewhere?) and `changes_in_window` (was there a deploy mid-run?).
5. **Report.** Verdict + evidence + gaps. Example finding format:
   "8/8/8 gave 17.9 files/s vs 10.3 baseline (+74%); at 16/16/8 throughput
   regressed to 16.0 with dsxa_elapsed 310→463ms — scanner saturation, not
   worker starvation (queue_depths showed ...)."

Known result so far (2026-12-18, shared DSXA): 1/1/1 → ~10.3 files/s,
8/8/8 → ~17.9, 16/16/8 → ~16.0. Upload via port-forward is ~0.5MB/s and is the
practical bottleneck for large gateway corpora — the GCS connector path avoids it.

## Failure diagnosis workflow

"file/sec is down" → `throughput_summary` for the drop → `latency_summary`
for the stage that grew → `queue_depths` for backup → `worker_status` +
`changes_in_window` for restarts/redeploys → `known_gaps` for blind spots.
Remember: infra-level signals (pod/node/syslog) are OUT of scope for this
service — that's the reporting worker's job; if the question is "is the node
healthy", say the tool can't answer it.

## Boundaries

- Read-only. You cannot restart pods, change config, or submit jobs through
  this MCP — recommend actions, don't take them (unless the user explicitly
  asks and it's safe; job submission goes through the REST API, not MCP).
- The MCP sees `dsx-connect-perf`. If the user means demo, say so and adjust.
- Secrets: never print the bearer token or DSN; they live in k8s secret
  `dsx-insights-env` and `.devin/mcp_config.local.json` (gitignored).
