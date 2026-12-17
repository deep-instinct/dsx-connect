# Performance Tuning with Job Comparisons

This guide explains how to measure and tune DSX-Connect and DSXA performance using the Job Comparison feature.

This is a procedural workflow.

For:

* Performance theory → see [Concepts → Performance & Throughput](../concepts/performance.md)
* Metric definitions → see [Concepts → Job Comparison Explained](../concepts/job-comparison.md)
* Infrastructure scaling mechanics → see [Scaling & Performance (Kubernetes)](../deployment/kubernetes/scaling.md)

## Goal of Performance Tuning

The goal is not maximum concurrency.

The goal is sustained, predictable throughput without saturating:

* Connector sources
* Network bandwidth
* DSXA capacity
* CPU or memory
* Operational budget

## DSX-Connect 2 throughput controls and defaults

These controls apply at different stages. Start with the documented defaults;
change them when a representative baseline shows a bottleneck. Operators should
not need to tune every deployment, but one concurrency setting cannot describe
both a small shared scanner and a dedicated high-volume scanner.

| Control | Meaning | Code default |
| --- | --- | --- |
| Scan worker `--prefetch-count` | RabbitMQ messages a worker can hold without acknowledging them; this is a message budget, not always a count of files or simultaneous scans. | `1` |
| `--scan-batch-window-size` | Groups eligible coarse scan-only messages for the batch coordinator. At `1`, the coordinator is disabled. | `1` |
| `--scan-batch-window-wait-seconds` | Maximum wait before processing a partially filled window. | `0.05` seconds |
| `--scan-batch-concurrency` | Concurrent read/scan coroutines inside the scan-only coordinator. It does not bound every other scan path. | `0`, meaning use prefetch |
| `--scan-batch-trust-items` | Avoids certain per-item database reads by trusting claimed scan-only message payloads. It does not skip scanning. | Enabled; relevant only when the coordinator is used |
| `--scan-batch-ack-mode` | When coordinated messages are acknowledged; changes recovery and redelivery behavior. | `completed` |
| Filesystem `DSXCONNECTOR_FULL_SCAN_ENQUEUE_CONCURRENCY` | Concurrent single-item scan-submission requests from the connector's full-scan handler, when batch enqueue is off. It feeds the queue rather than controlling DSXA scan concurrency. | `8` |

Filesystem enqueue concurrency does not control a console scan's API enumeration
and batch-job submission path. Increasing it will not accelerate a scan that does
not use the connector's single-item full-scan enqueue path.

The GKE evaluation values explicitly set one scan replica, prefetch `1`, and
batch concurrency `1`; the batch window is left at its default of `1`. Those are
conservative deployment overrides, not a measured throughput optimum. The
filesystem enqueue default is already `8`, not `1`.

For an initial **scan-only throughput experiment**, prefetch `16`, window `16`,
and concurrency `8` are a candidate configuration, not a validated default.
Keep acknowledgment mode `completed` and existing recovery behavior unchanged.
The batch coordinator applies only to eligible coarse scan-only requests; do not
extrapolate its results to remediation, DIANNA, delivery, or strict item-recovery
workflows. Use `--no-scan-batch-trust-items` when evaluating strict per-item
recovery/cancellation fidelity; strict item recovery takes a separate path.

Establish the conservative baseline, then compare concurrency `2`, `4`, and `8`
on the same corpus and scanner allocation. Record sustained backlog files/s,
file-size mix, DSXA response latency, CPU/memory, queue depth, errors and retries.
Include large files and archives before promoting a setting to a product default.
Treat acknowledgment and recovery changes as separate experiments. Publish a
validated configuration with its resource budget and workload limits; retain
advanced overrides for deployments outside those limits.

Helm replaces the worker `args` list rather than merging individual flags. Keep
all required flags when applying an overlay. See [resource recommendations](../dsx-connect-2/deployment/resource-recommendations.md)
for the conservative evaluation overlay and [connector batch benchmarks](connector-batch-benchmark-summary.md)
for results tied to specific hardware and scan-only workloads.

## Relay wakeup latency

The PostgreSQL relay enables `LISTEN/NOTIFY` automatically; there is no separate
enable flag. Outbox writers call `pg_notify` in their transaction and the relay
uses a persistent listener connection to wake promptly after commit. The default
five-second poll interval is the maximum wait for a fallback sweep, not a delay
imposed on every job. When a flush finds work, the relay immediately attempts
another flush rather than sleeping between batches.

Check the relay startup log for `outbox_wakeup: postgres_notify` and
`outbox_wakeup_ready: true`. Non-PostgreSQL repositories use polling. PostgreSQL
LISTEN requires a persistent session; transaction-pooling proxies can be
incompatible. The current listener has no automatic reconnect loop: monitor
listener failures and restart the worker after a connection failure. Keep the
timed sweep even with notifications because notifications are wakeup hints, not
the durable queue; pending work remains in the transactional outbox.

## Full Scan Operational Model

Full scans establish baseline coverage across a repository at a point in operational time.

Because protected repositories remain active during scanning, full scans should be treated as best-effort enumeration of a live data set rather than immutable point-in-time snapshots.

Continuous monitoring or event-driven protection maintains convergence by detecting:

* newly created objects
* modified objects
* overwritten objects
* post-scan changes

Operationally:

* full scans are recommended during lower repository activity when possible
* monitoring should remain enabled for steady-state protection
* protection coverage is achieved through the combination of baseline scanning and continuous monitoring

---

## Step 1 — Establish a Baseline

1. Deploy with default settings.
2. Run a full scan on a representative dataset.
3. Record:

    * Job time
    * Total bytes/sec
    * Scan bytes/sec
    * Avg Req ms
    * CPU and memory utilization
    * DSXA utilization

This baseline becomes your reference point.

Do not tune without one.

---

## DSX-Connect NG Local Batch Defaults

For large local `dsx_connect_v2` batch scans, use deferred publish by default.

Deferred publish means the API persists the parent job, job items, and outbox rows first.
The relay then publishes scan messages gradually, honoring the active scan-item cap.
This prevents a large batch submit from flooding RabbitMQ and keeps API operations such as Swagger, progress polling, and cancel responsive.

Recommended local stack for 10k-item validation:

```bash
dsx-connect-v2-local \
  --with-postgres-docker \
  --with-rabbit-docker \
  --scan-worker-prefetch-count 100 \
  --policy-worker-prefetch-count 100 \
  --result-sink-worker-prefetch-count 100 \
  --relay-max-active-scan-items 100 \
  --no-stream-logs \
  foreground
```

Equivalent source checkout invocation:

```bash
./.venv/bin/python dsx_connect_v2/dsx_connect_v2/local/dsx_connect_v2_local.py \
  --with-postgres-docker \
  --with-rabbit-docker \
  --scan-worker-prefetch-count 100 \
  --policy-worker-prefetch-count 100 \
  --result-sink-worker-prefetch-count 100 \
  --relay-max-active-scan-items 100 \
  --no-stream-logs \
  foreground
```

Recommended validation command:

```bash
./.venv/bin/python scripts/validate_v2_batch_proxy_reader.py \
  --scan-only \
  --sample-kind benign \
  --item-count 10000 \
  --submit-timeout-seconds 600 \
  --poll \
  --poll-mode progress \
  --poll-timeout-seconds 3600 \
  --poll-interval-seconds 10
```

`validate_v2_batch_proxy_reader.py` now enables deferred publish by default.
Use `--no-defer-publish` only for small diagnostic runs where inline publish behavior is the thing being tested.

Completion semantics:

- Scan/result telemetry relay is auxiliary. DSXA reports authoritative malicious scan outcomes to DSX Console; DSX Connect may still relay scan results, DIANNA results, and scan stats to Vector, SIEMs, or other configured sinks.
- A batch should not remain non-terminal just because auxiliary scan-result telemetry is still being emitted or retried.
- Required durable work still gates workflow completion: scan completion, policy decisions needed for remediation, and remediation actions when configured.

Operational knobs:

| Setting | Recommended local value | Purpose |
| --- | ---: | --- |
| `--relay-max-active-scan-items` | `100` | Caps queued/scanning/scanned scan items so cancellation drains the latest active batch instead of a huge Rabbit backlog. |
| `--scan-worker-prefetch-count` | `100` | Allows the scan worker to keep enough work in flight to exercise reader/DSXA throughput. |
| `--policy-worker-prefetch-count` | `100` | Lets policy evaluation keep pace with the active scan slice instead of serializing `scanned -> deliver/completed` transitions. |
| `--result-sink-worker-prefetch-count` | `100` | Lets result emission keep pace when scan, remediation, DIANNA, or workflow-summary results are enabled. |
| `--no-stream-logs` | enabled | Writes logs to files without pushing high-volume worker logs through the terminal. |
| `--poll-mode progress` | enabled for large jobs | Polls aggregate progress instead of fetching thousands of job-item records repeatedly. |
| `--submit-timeout-seconds` | `600` for 10k | Allows initial persistence of large batches without treating local DB pressure as a client timeout. |

For Colima-backed Docker on a development machine, verify the VM allocation rather than host RAM:

```bash
colima list
```

For 10k-item local testing, `6GiB` is workable but tight for Postgres plus RabbitMQ under load.
Prefer around `10-12GiB` if the host has enough headroom:

```bash
colima stop
colima start --cpu 4 --memory 10 --disk 80
```

or:

```bash
colima start --cpu 6 --memory 12 --disk 80
```

Restart the local DSX-Connect NG stack after changing Colima resources.

---

## Step 2 — Increase Scan Request Worker Concurrency

Concurrency is the primary throughput lever.

Increase modestly:

2 → 4 → 6

Helm example:

```bash
helm upgrade --install dsx -n dsx-connect \
  oci://registry-1.docker.io/dsxconnect/dsx-connect-chart \
  --set dsx-connect-scan-request-worker.celery.concurrency=4
```

Or in values.yaml:

```yaml
dsx-connect-scan-request-worker:
  celery:
    concurrency: 4
```

After each change:

* Re-run the same workload.
* Compare using Job Comparison.
* Observe CPU, memory, and DSXA saturation.

---

## Step 3 — Evaluate Throughput Gains

If:

* Total bytes/sec increases
* CPU and memory remain stable
* DSXA is not saturated

You may increase concurrency again.

Stop increasing concurrency when:

* Gains flatten
* CPU or memory saturate
* Network bandwidth peaks
* DSXA becomes the bottleneck
* Error rates increase

---

## Step 4 — Increase Replica Count

If per-pod resource limits are reached but cluster capacity remains:

Increase worker replicas.

Example:

```yaml
dsx-connect-scan-request-worker:
  replicaCount: 3
```

Replicas distribute workload across pods and nodes.

Re-test after each increase.

---

## Step 5 — Evaluate DSXA Capacity

If Scan Bytes/sec plateaus while Total Bytes/sec drops:

DSXA may be saturated.

Options:

* Increase DSXA resources
* Increase DSXA pod count (if in-cluster)
* Evaluate scan time per byte
* Review DSXA CPU utilization

Increasing DSX-Connect workers without DSXA capacity will only increase queue depth.

---

## Step 6 — Evaluate Connector and Network Limits

If workers appear idle:

* Connector enumeration may be slow.
* Asset may be too broad.
* Cloud API rate limits may be triggered.
* Network throughput may be saturated.

Consider:

* Asset-based sharding
* Multiple connector instances
* Narrower asset boundaries

---

## Step 7 — Use Job Comparison to Validate

After each change:

1. Re-run the same scan.
2. Compare jobs side-by-side.
3. Evaluate:

    * Lower total duration
    * Higher Total bytes/sec
    * Stable Scan bytes/sec
    * Acceptable Avg Req ms
    * Stable error rates

Change only one variable at a time.

---

## Capacity Planning with Projections

Use:

* Estimated Job Time: 1GB / 1TB
* Estimated DSXA Time projections

To answer:

* Can this configuration handle my dataset?
* Is this SLA realistic?
* Does increasing concurrency materially reduce projected time?

Always validate projections with representative workloads.

---

## Cost-Aware Decisions

Performance tuning is also cost tuning.

Example:

* Configuration A: 5 hours
* Configuration B: 4.5 hours
* Configuration B uses 40% more CPU

The correct configuration is the one that:

* Meets SLA
* Remains stable
* Minimizes cost

Fastest is not always best.

---

## When to Stop Tuning

Stop when:

* Throughput gains flatten
* Infrastructure approaches safe utilization
* DSXA is fully utilized
* Stability declines
* Cost outweighs benefit

Performance tuning is an optimization process — not a race.
