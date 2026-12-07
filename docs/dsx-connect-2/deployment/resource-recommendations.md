# Resource recommendations

Plan the core services, connectors, and scanner together before enabling scanning. The values below are **initial sizing recommendations**, not tested throughput guarantees or production minimums. File sizes, transfer speeds, DSXA policy, queue depth, and retention can change the requirements substantially.

DSX-Connect 2 uses PostgreSQL and RabbitMQ. Its resource budget differs from the Redis/Celery deployment described in the v1 guide.

## Choose a starting environment

| Environment | Suggested allocation | Initial scan configuration |
| --- | --- | --- |
| Small evaluation, external DSXA | 4–8 vCPU, 8–16 GiB RAM for core services and one connector | One scan pod, prefetch 1, batch concurrency 1 |
| Shared evaluation, DSXA in the same cluster | 8–16 vCPU, 24–32 GiB RAM for core, connectors, scanner, and node headroom | Start with one concurrent upload; increase only after measuring scanner responsiveness |
| Staging or production | Size from representative workload measurements, availability requirements, and retention | Separate service budgets; validate queue recovery and scanner capacity before scaling |

These allocations describe an initial environment, not a promise that every combination of component limits will fit. Sum requests across all replicas and leave room for the operating system and Kubernetes. Allow rollout headroom: replacing a pod can temporarily run an additional replica. External databases, brokers, or scanners require their own capacity budget.

## Component starting points

Values are **per pod**. CPU `1000m` equals one vCPU. Requests reserve scheduling capacity; limits bound container consumption.

| Component | CPU request | CPU limit | Memory request | Memory limit |
| --- | ---: | ---: | ---: | ---: |
| API / Operator Console | 250m | 1 | 256Mi | 1Gi |
| Scan worker | 250m | 1 | 256Mi | 1Gi |
| Other workers, per role | 100m | 1 | 128Mi | 512Mi |
| Repository connector | 100m | 1 | 256Mi | 1Gi |
| PostgreSQL, evaluation instance | 250m | 2 | 512Mi | 2Gi |
| RabbitMQ, evaluation instance | 250m | 2 | 512Mi | 2Gi |
| DSXA, if deployed in the cluster | 1 | 4 | 2Gi | 8Gi |

Use the DSXA version's supported configuration and validate these scanner values against the files and policy you intend to scan. Large files and simultaneous uploads can require much more memory than idle measurements suggest. A memory limit can cause an OOM termination; it prevents one container from consuming unbounded host memory but does not make a workload sustainable.

The current core chart renders `workers.<role>.resources`; the scan defaults are a 250m / 256Mi request and 1 CPU / 1Gi limit. The remaining rows above are recommendations, **not automatic chart defaults**. API, PostgreSQL, RabbitMQ, DSXA, and connector limits must be applied through the deployment mechanism supported by their chart/manifests. Inspect rendered manifests to confirm the settings are present; adding an unrecognized values key does not configure a container.

## Start with bounded concurrency

More worker pods can increase upload pressure without increasing scanner throughput. Budget all callers sharing DSXA, including applications outside DSX-Connect. Slow repository transfers can occupy scanner HTTP workers even when CPU usage is low. Leave capacity for health and configuration requests.

A conservative scan-worker values overlay is:

```yaml
workers:
  scan:
    enabled: true
    replicaCount: 1
    resources:
      requests:
        cpu: 250m
        memory: 256Mi
      limits:
        cpu: "1"
        memory: 1Gi
    args:
      - "--prefetch-count"
      - "1"
      - "--scan-batch-concurrency"
      - "1"
```

Merge this into a complete deployment configuration; it does not configure the database, queue, scanner, or other worker roles. Helm replaces the `args` list, so retain any other arguments required by your deployment. Set both prefetch and batch concurrency: controlling batch concurrency alone does not bound every scan path.

The current scan preparation workflow is process-local. Use **one API replica and one API process**; API autoscaling requires shared preparation coordination first.

## File sizes and staging

Set `DSX_CONNECT_V2_SCANNER__MAX_FILE_SIZE_BYTES` to the intended ceiling, taking DSXA policy and transport constraints into account. Its default is **2147483648 bytes (2 GiB)**. This setting is not automatically synchronized with DSXA policy.

Workers reject known oversized files with `content_too_large`; this is an unscanned outcome, not a clean verdict or deletion of the source file. Size metadata is checked before acquisition, and acquired content length is checked before upload. Builds containing the additional local-file guard also verify the file's actual size. Missing or inaccurate remote lengths still require bounded streaming safeguards.

Large-file staging through `/scan/by_path` and a dedicated queue are planned work. Do not increase binary upload limits as a substitute for implementing and sizing that path.

## Storage and retention

Use persistent volumes for PostgreSQL and RabbitMQ, and for connectors that retain monitoring checkpoints. For a small evaluation, start with **20 GiB for PostgreSQL** and **10 GiB for RabbitMQ**, then size from observed growth. These are allocation recommendations; configure persistence explicitly and check the available storage class.

Provision node/image/log capacity separately from those volumes. Keep at least **20% free disk headroom** as an initial operating target, and alert before storage pressure develops. Temporary reads, upload caches, future staging, image pulls, logs, and rolling upgrades compete for capacity. Size temporary storage for the largest admitted files multiplied by the number that may be staged concurrently.

For sustained use, define job/result retention, log rotation, database backups, restore tests, and queue recovery expectations. Increasing disk capacity without retention does not bound long-term growth.

## Validate before increasing load

1. Scan a small approved asset and verify end-to-end results.
2. Test representative file sizes and types, including files near the configured limit.
3. Observe CPU, memory, OOM/restart counts, temporary disk usage, queue age, and DSXA health while scanning.
4. Increase concurrency in small steps. Stop increasing it when queue latency, transfer errors, throttling, or health response times worsen.
5. Test recovery from a worker or scanner restart before enabling broader schedules and monitoring.

A growing queue can mean a slow scanner, slow repository reads, or downstream processing delays. Identify the bottleneck before adding workers. If the node becomes unresponsive, inspect operating-system and hypervisor CPU/storage contention as well as container metrics.

Continue with [core deployment](kubernetes.md) and [connector deployment](connectors/index.md).
