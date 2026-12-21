# perf-chaos-bot — failure injection + recovery verification

Weekly (Sundays 08:17 UTC) and on-demand chaos testing for `dsx-connect-perf`.
Each run submits real scan jobs, injects a failure mid-flight, and verifies
recovery using dsx-insights as the oracle — no human in the loop.

## Scenarios

| Scenario | What it does | Pass criteria |
|---|---|---|
| `orphan_job` | Submits a 10-item batch and **never polls progress** | Reconciler sweep still drives job to `completed` (~50s observed) |
| `scan_worker_kill` | 500-item batch; deletes a scan pod at ≥50% | Job completes 500/500, pods recover to full replica count |
| `connector_bounce` | 500-item batch; deletes the GCS connector pod at ≥50% | Job completes, zero non-completed items (proxy reads recover) |
| `rabbitmq_bounce` | Restarts RabbitMQ mid-job (opt-in) | Job completes — most disruptive, enable via `CHAOS_SCENARIOS` |

First full run (2026-12-21): **3/3 passed** — orphan 50.6s to terminal,
scan-kill 500/500 in 21.3s pipeline, connector-bounce 500/500 in 38.8s.

## Deploy

```bash
CTX=<kube-context>
cd deploy/gke/chaos-bot
kubectl --context $CTX apply -f rbac.yaml
# reuses perf-bench-manifest ConfigMap (deploy/gke/perf-benchmark/)
kubectl --context $CTX -n dsx-connect-perf create configmap perf-chaos-runner \
  --from-file=runner.py=runner.py   # delete+create, not apply (annotation limit n/a but keep consistent)
kubectl --context $CTX apply -f cronjob.yaml
```

## Run manually

```bash
kubectl --context $CTX -n dsx-connect-perf create job --from=cronjob/perf-chaos-bot \
  chaos-$(date +%Y%m%d-%H%M%S)
kubectl --context $CTX -n dsx-connect-perf logs job/<name> -c chaos | grep chaos-result
```

## Notes

- RBAC is pods get/list/delete only, namespace-scoped (`rbac.yaml`).
- Results are structured `[chaos-result]`/`[chaos-summary]` JSON lines in Job
  logs; underlying jobs are also queryable via insights `recent_jobs`/
  `job_detail` (idempotency keys prefixed `chaos-`).
- `CHAOS_SCENARIOS` env selects scenarios; default excludes `rabbitmq_bounce`.
- Failed scenarios exit non-zero → failed Job (kept 3 in history).
- Runs against whatever config is currently deployed — a throughput or
  recovery regression shows up as a failed scenario or slower pipeline_seconds.
