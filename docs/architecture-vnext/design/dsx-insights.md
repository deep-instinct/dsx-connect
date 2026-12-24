# DSX-Insights — Diagnostics, Observability, and Reporting Service

Status: design proposal
Scope: DSX-Connect v2 only

## Purpose

`dsx-insights` is a read-only service deployed in-cluster as a standard part of
DSX-Connect v2. It exists for two related reasons:

1. **Diagnosis.** Answer questions like "files/sec dropped yesterday — what
   changed, and why?" by giving assistants (and humans) cheap access to the
   evidence: throughput, latency, queue state, worker health, configuration
   changes, and logs.
2. **Reporting.** The same aggregate data powers scan reports, job summaries,
   and trend digests for operators and customers.
3. **Benchmarking and regression detection.** Agents (or CI) can run
   controlled experiments — different worker configs, connector versions,
   scanner settings — and use `compare_windows` / digest deltas to decide
   whether a change improved or regressed throughput, latency, or verdict
   handling. This makes "did version X make it faster?" an evidence-backed
   question instead of a vibe.

The service is an **evidence layer, not an analyst**. It returns structured
facts, measurements, and explicit gaps. Correlation and causal reasoning are
the consumer's job (human or LLM via MCP).

### Scope boundary: domain diagnostics, not infrastructure monitoring

dsx-insights answers **DSX-Connect-shaped questions** over the application's
own data plane:

- "file/sec on the GCS connector is down — what happened?" → job items,
  stage timings, connector heartbeats, queue depths, config changes
- "what happens when scan workers go from 2 to 4?" → `compare_windows`
  across labeled experiment configurations
- "at what load does autoscaling spawn workers / what is the optimal
  resource allocation per node?" → benchmarking evidence (throughput
  curves, latency percentiles, stage breakdowns) that an agent reasons
  over; insights supplies measurements, not the verdict

Generic infrastructure watching — syslog, pod/node/VM metrics, Kubernetes
events, cluster and host health — is explicitly **out of scope**. That is
the reporting worker's / external watch service's job (the layer that
"watches this cluster and the VM it's on"). dsx-insights may *consume* that
layer's output as evidence input (e.g., a pod restart timestamp as a
correlation candidate) but does not collect or own it.

## Design Principles

- **Read-only everywhere.** Dedicated Postgres role, RabbitMQ management API
  reads, Kubernetes get/list RBAC only. No writes to job state, queues, or
  cluster resources.
- **Reuse the aggregate layer.** `cp_daily_scan_aggregates`,
  `cp_daily_aggregate_queue`, `cp_management_workers`, and the
  `jobs/dashboard.py` / `jobs/daily_aggregates.py` query code already produce
  time-series-friendly shapes (per-UTC-day verdicts, file types, quarantine
  counts, scan_worker/DSXA/job-duration percentiles). dsx-insights queries
  these tables directly rather than recomputing from `cp_job_items`.
- **Evidence-shaped responses.** Every endpoint returns measurements with
  provenance: source, window, sample counts, `as_of` timestamps, and a
  `gaps` field for known missing history.
- **Direct data access over API obfuscation.** Postgres and RabbitMQ are read
  directly so statistics are computed server-side over full populations, not
  sampled through UI-facing endpoints.

## Data Sources

| Source | Access | What it provides |
| --- | --- | --- |
| PostgreSQL (`dsx_insights_ro` role) | direct SQL, read-only | daily aggregates, job/item stage timing, outbox state, management worker heartbeats, settings audit |
| RabbitMQ management API | HTTP read | per-queue depth, message rates, consumer counts |
| Kubernetes API | in-cluster SA, get/list only | DSX-Connect pod args/replicas/restarts, deployment rollout state, events relevant to our components, helm release secrets — *not* general node/VM/syslog telemetry |
| Helm release secrets | via Kubernetes API | per-revision values — the config-change history for "what changed" |

### Configuration history

`sh.helm.release.v1.*` secrets in the namespace store the values used at each
revision. dsx-insights can diff consecutive revisions to surface deploy-driven
changes (image tags, replica counts, worker args, env). Changes made outside
Helm (kubectl edits, manual scaling) appear as live-vs-last-known-helm diffs
and are reported as such. Gaps are stated explicitly; we do not pretend
complete history exists.

## Surfaces

### REST API (humans, console, reports)

- `GET /insights/throughput?window=...` — bucketed files/sec, bytes/sec,
  backed by daily aggregates + finer windows where detail exists
- `GET /insights/latency` — scan_worker / DSXA / job-duration percentiles
  over time (reuses `TIMINGS_SQL` shapes)
- `GET /insights/verdicts` — verdict and file-type mix over time
- `GET /insights/jobs/{id}/report` — per-job scan report (items, verdicts,
  actions, stage timing, failures)
- `GET /insights/digest?window=...` — operator digest: throughput, verdict
  mix, top connectors, anomalies vs. prior period
- `GET /insights/changes` — detected changes in the window (deployments,
  restarts, config diffs, connector registrations)
- `GET /insights/gaps` — what history is unavailable and why

### MCP endpoint (agents)

Streamable-HTTP MCP server exposing the same capabilities as tools, so an
assistant can answer "what happened yesterday" by pulling evidence packets:

- `throughput_summary(window)` / `compare_windows(a, b)`
- `job_stage_breakdown(job_id | window)`
- `queue_depths()`, `worker_status()`, `connector_health()`
- `config_snapshot()` + `config_history()`
- `changes_in_window(window)`
- `logs_search(component, window)` — bounded, redacted

Benchmarking note: experiment tooling should treat each run as a labeled
window (job batch ID, config snapshot hash, image tags) so comparisons are
reproducible. `config_snapshot()` + `config_history()` are what let an agent
prove two runs actually differed only in the intended knob.

Auth: bearer token, terminated at the existing TLS proxy alongside the
console/DSXA endpoints.

### Report delivery (v1 scope)

Reports are generated **on demand via API** in v1. Scheduled/automated
delivery (digests pushed to email/chat/object storage) is a later phase; the
`cp_management_tasks` pattern used by daily aggregates is the natural host
for scheduled report generation when we get there.

## Deployment

- New optional component in `dsx_connect_v2/deploy/helm` — enabled by a
  values flag, default off for minimal installs.
- Dedicated Postgres role `dsx_insights_ro` created by migration with
  SELECT-only grants on the aggregate/management tables (and read-only views
  where detail queries are needed).
- In-cluster ServiceAccount with a narrowly-scoped Role: get/list pods,
  deployments, replicasets, events, configmaps, and helm release secrets —
  scoped to DSX-Connect components, not cluster-wide infra telemetry.
- No public exposure by default; MCP endpoint sits behind the existing
  internal/private path or the TLS proxy with token auth.

### Failure domains

An in-cluster dsx-insights shares the cluster's failure domain: if the
cluster dies, the service *and* its data sources (Postgres, RabbitMQ,
Kubernetes API) die together. This is acceptable because deep post-mortem
on a dead cluster is the reporting worker / external watch service's job —
that layer is designed to observe from outside and survives cluster loss.

What dsx-insights owes the dead-cluster case is narrower: **last-known
state**. If the reporting layer captures periodic snapshots (throughput,
config fingerprint, connector health), an external or restarted insights
instance can answer "what was the system doing when it died" without live
data sources. v1 does not implement this; the design note is that insights'
responses should be snapshot-friendly (self-contained evidence envelopes)
so they can be persisted by whatever external reporting exists.

## Non-Goals (v1)

- No write operations: no scaling, no rescans, no config changes, no queue
  purges. Those are separate future capabilities requiring explicit
  authorization.
- No replacement for the operator console — insights feeds it, doesn't
  subsume it.
- No v1 (`dsx_connect`) support.
- No ML/anomaly detection in v1 — "anomalies" in digests are threshold-based
  deltas vs. prior periods, clearly labeled as such.

## Documentation

Public MkDocs documentation for operationalizing the MCP endpoint (connecting
clients, auth, example prompts, interpreting evidence/gaps) belongs under the
Operations section alongside `dsx-connect-2/operations/` — e.g.
`operations/insights-mcp.md` — once the service exists.

## Open Questions

- Exact tool granularity for MCP — start coarse (6–8 tools) and split only if
  agents misuse them.
- Whether log access goes through Kubernetes Logs API directly or a
  lightweight in-cluster log query (Loki/Cloud Logging) — depends on what the
  cluster actually runs.
- Retention: daily aggregates already persist independently of detail
  retention; confirm insights never queries raw `cp_job_items` for windows
  beyond detail retention without flagging the gap.
- Interface to the reporting/watch layer: which infra signals (pod restarts,
  node health, deploy events) does it expose, and in what form can insights
  consume them as correlation evidence?
