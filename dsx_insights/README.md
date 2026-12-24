# dsx-insights

Read-only diagnostics, observability, and reporting service for DSX-Connect v2.

Design doc: `docs/architecture-vnext/design/dsx-insights.md`

## What it is

An evidence layer — not an analyst. It returns structured facts, measurements,
and explicit gaps about the DSX-Connect pipeline so humans, dashboards, report
generators, and LLM agents can answer questions like "files/sec dropped
yesterday — what changed, and why?"

## Surfaces

- **REST API** — `GET /insights/throughput`, `/insights/latency`,
  `/insights/workers`, `/insights/queues`, `/insights/changes`,
  `/insights/gaps`, `/insights/health`
- **MCP endpoint** — streamable HTTP at `/mcp` (stateless, JSON responses)
- **Reports** — the same aggregates feed scan reports and digests (v1: on-demand)

## Data sources (all read-only)

| Source | Access |
| --- | --- |
| PostgreSQL | dedicated `dsx_insights_ro` role; sessions forced `default_transaction_read_only` |
| RabbitMQ management API | queue depths/rates/consumers |
| Kubernetes API | helm release secrets (config history), pod/restart data |

## Configuration

Env prefix `DSX_INSIGHTS__`:

- `DSX_INSIGHTS__POSTGRES_URL` — read-only DSN
- `DSX_INSIGHTS__RABBITMQ_MGMT_URL` / `__RABBITMQ_MGMT_USER` / `__RABBITMQ_MGMT_PASSWORD`
- `DSX_INSIGHTS__AUTH_TOKEN` — bearer token; required on all endpoints when set
- `DSX_INSIGHTS__NAMESPACE` — for helm-secret history (auto-detected in-cluster)

## Run

```bash
pip install -e dsx_insights
uvicorn dsx_insights.app:app --host 0.0.0.0 --port 8095
```

## Status

v0.1 skeleton: evidence envelope, daily-aggregate throughput, worker
heartbeats, RabbitMQ queue depths, helm-revision change detection, known-gaps
reporting, MCP tools mirroring the REST surface. Latency persistence and
sub-day throughput are documented gaps pending aggregate-schema additions.
