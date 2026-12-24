# DSX-Connect NG — Overview

`dsx_connect_v2` is the next-generation DSX-Connect control plane. It is a
standalone application boundary: it does not import from legacy `dsx_connect.*`
and does not reuse legacy database tables.

Its job is to orchestrate malware scanning and governed file workflows across
enterprise data sources, using the Deep Instinct Scanner (DSXA) as the scanning
engine.

## What It Does

- **Registers integrations and connectors.** External systems (connectors,
  gateway applications) enroll with the control plane, declare capabilities,
  and maintain presence via heartbeats with lease tracking.
- **Defines protected scopes.** Administrators declare which resources
  (buckets, shares, paths) are protected, with per-scope post-scan policy.
- **Accepts scan/transfer jobs.** Clients submit single or batch jobs
  describing files to scan or transfer. The control plane stores job and
  per-item state in PostgreSQL — it never handles file bytes itself.
- **Orchestrates workers via RabbitMQ.** An outbox pattern publishes job work
  to queues; dedicated workers perform reading, scanning, policy evaluation,
  remediation, and result delivery.
- **Tracks everything.** Every job item moves through explicit stages
  (scan → policy → remediation → delivery → DIANNA) with durable state,
  retries, dead-lettering, and progress reporting.

## Architecture at a Glance

```text
Connectors / Clients / File Gateway
        │  (metadata only: object identity, content source, policy hints)
        ▼
┌─────────────────────────────────────────────┐
│  FastAPI app (dsx_connect_v2)               │
│                                             │
│  /control-plane  integrations, scopes,      │
│                 connector registration      │
│  /execution     jobs, job items, outbox     │
│  /files         gateway destinations,       │
│                 file transfers              │
└──────┬───────────────────────┬──────────────┘
       │                       │
       ▼                       ▼
  PostgreSQL               RabbitMQ
  (cp_jobs,               (dsx.ng.* queues,
   cp_job_items,           outbox → relay
   cp_job_outbox,          worker)
   connector leases)
       │
       ▼
  Workers
  ├── relay      outbox → RabbitMQ publisher
  ├── scan       read bytes → DSXA scan
  ├── policy     verdict → policy decision
  ├── remediation delete/move/tag via connector
  ├── result-sink structured output (stdout/jsonl)
  └── dianna     deeper analysis hook
```

## The File Workflow

1. **Discovery/enqueue.** A connector runs `full_scan` (or a client submits a
   transfer), producing *metadata-only* scan requests — object identity,
   location, size hints. No file bytes pass through the control plane.
2. **Job persistence.** `JobService` writes `cp_jobs`, `cp_job_items`, and
   `cp_job_outbox` rows transactionally, then publishes to RabbitMQ via the
   outbox (with fair per-job selection so large jobs can't starve small ones).
3. **Scan.** The scan worker resolves a *reader strategy* (`proxy`, `native`,
   `cached`, `quarantine`) to obtain bytes — typically streaming them from the
   connector's `read_file` endpoint — and uploads them to DSXA via
   `dsxa_sdk_py` (`/scan/binary/v2` chunked streaming, or `/scan/by_path` for
   large files).
4. **Verdict → policy → remediation.** The DSXA verdict lands on the job
   item's scan stage; the policy stage decides; the remediation stage calls
   back into the connector (`item_action`: delete/move/tag) if required.
5. **Results.** Progress is queryable at
   `GET /execution/jobs/{job_id}/progress`; terminal results flow to the
   result-sink worker.

## Key Design Principles

- **Control plane owns orchestration, not bytes.** File content moves
  connector → worker → DSXA; Postgres stores identities, stages, and results.
- **Connectors are capability providers**, not policy engines. They expose
  discover/read/remediate/event capabilities; products orchestrate workflows.
- **Durable by default.** PostgreSQL for state, RabbitMQ for work distribution,
  transactional outbox for reliable publishing, retry queues + DLX for failure
  handling.
- **API families stay separate.** Control-plane, execution, and UI routes are
  distinct surfaces with distinct callers.
- **Isolation from v1.** No legacy imports, no shared tables — NG can evolve
  without being coupled to `dsx_connect` v1.

## Major Components

| Area | Location | Purpose |
| --- | --- | --- |
| API routes | `dsx_connect_v2/api/routes/` | control_plane, execution, file_gateway, UI |
| Control plane | `control_plane/` | integrations, scopes, connector leases, gateway apps |
| Jobs | `jobs/` | service, models, contracts, RabbitMQ bus, Postgres repo |
| Workers | `workers/` | relay, scan, policy, remediation, result-sink, dianna |
| Readers | `readers/` | byte-acquisition strategies (proxy/native/cached/quarantine) |
| Config | `config.py` | pydantic-settings; env prefix `DSX_CONNECT_V2__` |
| Migrations | `migrations/` | SQL schema (control plane, jobs, outbox, items, leases) |
| SDK | `dsxa_sdk_py/` (repo root) | typed sync/async DSXA client used by workers |

## Configuration

All settings are pydantic-settings with `DSX_CONNECT_V2__` prefixes, e.g.:

- `DSX_CONNECT_V2_POSTGRES__URL` — durable state store
- `DSX_CONNECT_V2_RABBITMQ__URL` — job bus
- `DSX_CONNECT_V2_SCANNER__MODE` — `stub` | `dsxa` | `auto`
- `DSX_CONNECT_V2_SCANNER__TRANSPORT` — `binary_stream` | `by_path`
- `DSX_CONNECT_V2_SCANNER__HTTP_MAX_CONNECTIONS` — DSXA client pool bound
- `DSX_CONNECT_V2_GATEWAY__*` — file-gateway upload/auth settings

See `config.py` for the full surface and `docs/` for deeper architecture,
runtime, and API-boundary documentation.
