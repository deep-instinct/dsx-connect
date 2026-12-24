# perf-gcs-benchmark — unattended GCS batch benchmark

Runs the fixed 1000-file corpus (`manifest.json`, `lg-scale-test/142617docs`,
proxy reader, `deferPublish`) against `dsx-connect-perf` on a schedule and
after platform upgrades. Results land in `cp_jobs`/`cp_job_items` (queryable
via the dsx-insights MCP `recent_jobs`/`job_detail`) and as a structured
`[bench-result]` JSON line in each Job's logs.

## Deploy

```bash
CTX=gke_se-project-388112_us-east4_gs-cluster
cd deploy/gke/perf-benchmark

# NOTE: use `create` (not `apply`) for the manifest ConfigMap — `apply` fails
# because the last-applied annotation would exceed the 256KiB annotation limit.
kubectl --context $CTX -n dsx-connect-perf delete configmap perf-bench-manifest --ignore-not-found
kubectl --context $CTX -n dsx-connect-perf create configmap perf-bench-manifest \
  --from-file=manifest.json=manifest.json
kubectl --context $CTX -n dsx-connect-perf delete configmap perf-bench-runner --ignore-not-found
kubectl --context $CTX -n dsx-connect-perf create configmap perf-bench-runner \
  --from-file=runner.py=runner.py
kubectl --context $CTX apply -f cronjob.yaml
```

## Run manually (e.g. right after a helm upgrade)

```bash
kubectl --context $CTX -n dsx-connect-perf create job --from=cronjob/perf-gcs-benchmark \
  perf-bench-$(date +%Y%m%d-%H%M%S)
kubectl --context $CTX -n dsx-connect-perf logs job/<name> -c bench | grep bench-result
```

## Notes

- Schedule is `17 6 * * *` UTC in `cronjob.yaml`; change and re-apply to move it.
- `concurrencyPolicy: Forbid` prevents overlapping runs.
- The runner exits non-zero if the job doesn't reach `completed`, so failed
  runs show up as failed Jobs (kept: `failedJobsHistoryLimit: 3`).
- Results are also visible through the insights MCP: `recent_jobs` lists each
  run (`source=throughput_benchmark`), `job_detail` gives pipeline_seconds and
  stage latency percentiles. Compare windows with `compare_windows`.
- If the corpus should change, regenerate `manifest.json` from a new object
  list and re-apply the `perf-bench-manifest` ConfigMap — past results remain
  comparable only within the same manifest.
- `manifest.json` is environment-specific: `integration_id` is baked in as
  the perf GCS integration (`int_0a9e...`). If connectors re-register and the
  ID changes, update the manifest and recreate the ConfigMap (`create`, not
  `apply` — see deploy notes).
- Baseline at deploy time (2026-12-19): ~47.8 files/s with 4 scan replicas,
  dedicated 4CPU DSXA, GCS connector 4CPU.
