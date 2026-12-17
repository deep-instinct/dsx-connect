# GKE scan-only tuning check — December 17, 2026

This experiment evaluates a scan-only throughput preset, not a universal default.
It uses the existing GKE lab, one scan worker, one DSXA scanner, PostgreSQL,
RabbitMQ, and the GCS connector's proxy reader. No source files were moved,
quarantined, or deleted by these scan-only jobs.

## Fixed workload and controls

- 512 existing objects in `gs://lg-scale-test/142617docs/`, frozen before runs.
- Total content: 167.46 MiB; median file size: 66,188.5 bytes; largest: 4.90 MiB.
- Deterministic seed `20261217`, selected from the first 3,000 uploaded object
  metadata records, with an 8 MiB eligibility cap. This is an early subset of the
  larger upload, not a random sample of all 142,613 files.
- Mixed PDF, Office, text/HTML, image and other formats, including three small
  gzip files. Large archives and files over 8 MiB were not exercised.
- Coarse batch recovery, scan-only requests, deferred outbox publication,
  `readerStrategy=proxy`, identical file order, one scan worker throughout.
- Unchanged relay behavior, with a live PostgreSQL LISTEN session verified.
- Source upload continued during all runs; this was a shared evaluation lab,
  not an isolated capacity certification.

The scanner requests 500m CPU / 2Gi memory and has no explicit CPU/memory limit.
The scan worker requests 100m CPU / 256Mi and is limited to 1 CPU / 1Gi. No
replicas or resource allocations were changed for the comparison.

The conservative configuration is prefetch `1`, batch window `1` (coordinator
inactive), and batch concurrency `1`. The candidate is prefetch `16`, batch
window `16`, concurrency `8`, acknowledgment mode `completed`, and trusted
scan-only items enabled. This comparison measures the combined configuration
change, not the isolated contribution of each setting.

## Results

| Run | Configuration | Files | Failed | Job seconds | Files/s | Middle 80% terminal files/s | DSXA median / p95 ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Baseline B | 1 / 1 / 1 | 512 | 0 | 101.75 | 5.03 | 5.34 | 131 / 317 |
| Candidate B | 16 / 16 / 8 | 512 | 0 | 22.79 | 22.46 | 25.26 | 279 / 500 |
| Warmed baseline D | 1 / 1 / 1 | 512 | 0 | 86.21 | 5.94 | 6.23 | 106 / 241 |
| Candidate C, after old pod deletion | 16 / 16 / 8 | 512 | 0 | 24.46 | 20.93 | 26.55 | 258 / 477 |

Job throughput is file count divided by persisted job creation-to-completion
elapsed time. The middle-80% metric uses the 10th-to-90th-percentile terminal
completion timestamps, reducing startup and drain effects. It is a descriptive
backlog-period rate, not a guarantee of sustained long-run capacity. DSXA elapsed
includes reader/transport effects in the streaming request path; it is not purely
scanner engine execution time.

Spot scanner requests returned HTTP 200. Sampled scanner memory stayed near
1.75GiB, with no observed scanner restart. Resource samples were sparse and the
metrics server averages usage; they are not a reliable peak-memory bound.

Transition runs Candidate A and Baseline C were excluded after scanner timestamp
intervals revealed nine overlapping reads/scans. A terminating old worker could
still consume during a rolling update, despite the replacement becoming ready.
Clean Baselines B/D had at most one overlapping scan, and Candidates B/C had eight.
Subsequent runs wait for the old pod to disappear before submission.

An earlier attempt failed because the manually constructed proxy read payload
used an incompatible bucket/key format. It is excluded from these performance
results. A single-item probe validated the corrected payload before Baseline B.

Job IDs:

- Baseline B: `job_1430ea7a602f4bf5815f01f769986ec2`
- Candidate B: `job_55e57c6ac978464c8bd8bcf6d48afe54`
- Baseline D: `job_fb4fb51611154a14a82a80387f3addec`
- Candidate C: `job_76187e3d1aa04082a6c9dbec95f9048f`

## Default decision

The clean results support about 3.5–4.5x scan-only throughput gain
on this corpus, with increased per-file scanner latency. Preserve the conservative
shared-worker default until larger files, long runs, remediation/delivery,
cancellation and recovery have been tested at higher prefetch.

The candidate is available as `deploy/gke/scan-only-throughput-values.yaml` for
explicit evaluation. It changes scan-worker arguments generally; validate other
workflows before applying it to a worker that also handles those workflows.
The experiment restores the original conservative worker arguments afterward.
PostgreSQL notifications already activate automatically and need no tuning flag.

See [throughput controls and defaults](../../operations/performance-tuning-job-comparisons.md#dsx-connect-2-throughput-controls-and-defaults).
