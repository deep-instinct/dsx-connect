# Benchmarking DSX-Connect 2

Use a layered benchmark so DSX-Connect 2 results can be compared fairly with older DSX-Connect 1G runs.

The goal is to separate:

* connector enumeration time
* connector proxy read time
* DSXA scan time
* queue and persistence overhead
* policy, remediation, and result delivery overhead

## Compare Equivalent Shapes

When comparing with 1G, keep these inputs consistent:

| Input | Guidance |
| --- | --- |
| Dataset | Use the same bucket, prefix, object count, and approximate byte mix. |
| DSXA scanner | Use the same scanner deployment and resources. |
| Connector | Record connector image version and replica count. |
| DSX-Connect | Record image/chart version, worker replicas, prefetch, and scan concurrency. |
| Result mode | Do not compare scan-only runs to policy/remediation workflow runs as if they are the same workload. |

Old 1G GCS batch reference from local benchmark work:

| Connector | Corpus | Batch enqueue | Batch total |
| --- | ---: | ---: | ---: |
| Google Cloud Storage | `1002` | `11s` | `159s` |

That is about `6.3 files/s` end to end.

## Run A DSX-Connect 2 Protected-Scope Benchmark

Start a protected-scope scan and watch it to completion:

```bash
export DSX_CONNECT_URL="https://dsx-connect.10.2.4.103.nip.io/api/v1"
export SCOPE_ID="<scope-id>"

./scripts/benchmark_v2_job.py \
  --api-base-url "$DSX_CONNECT_URL" \
  --scope-id "$SCOPE_ID" \
  --label "2G GCS protected scope" \
  --mode "2g-gcs-protected-scope" \
  --reader-strategy proxy \
  --limit 1000 \
  --poll-interval-seconds 5 \
  --progress-item-limit 1000 \
  --sample-items-limit 100 \
  --insecure \
  --output-json /tmp/dsx-connect-2-gcs-benchmark.json
```

Omit `--insecure` when the HTTPS certificate is trusted.

The script prints:

* progress events while the job runs
* final JSON summary
* a Markdown table row for benchmark notes

## Watch An Existing Job

If a scan is already running:

```bash
export JOB_ID="<job-id>"

./scripts/benchmark_v2_job.py \
  --api-base-url "$DSX_CONNECT_URL" \
  --job-id "$JOB_ID" \
  --label "2G GCS existing job" \
  --mode "2g-gcs-existing-job" \
  --poll-interval-seconds 5 \
  --progress-item-limit 1000 \
  --sample-items-limit 100 \
  --insecure
```

## Compare GCS Reader Throughput

Use the reader-only benchmark when the question is `proxy` versus `native` read speed. This benchmark streams bytes from the same GCS objects through each reader path without DSXA, RabbitMQ, policy, remediation, or result delivery in the measurement.

```bash
export GOOGLE_APPLICATION_CREDENTIALS="$HOME/.dsx-connect-local/google-cloud-storage-connector-2g/gcp-sa.json"

./scripts/benchmark_gcs_readers.py \
  --bucket lg-test-01 \
  --prefix benchmarks/1kdocs \
  --limit 1000 \
  --mode both \
  --proxy-endpoint http://127.0.0.1:8595/google-cloud-storage-connector/read_file \
  --concurrency 8 \
  --chunk-size 1048576 \
  --output-json /tmp/dsx-gcs-reader-benchmark-1000-c8.json
```

For lab runs, point `--proxy-endpoint` at the connector `read_file` endpoint reachable from the benchmark host. Native mode uses `GOOGLE_APPLICATION_CREDENTIALS` and reads GCS directly from the benchmark process.
DSX-Connect 2 reader chunk size is controlled by `DSX_CONNECT_V2_READERS__CHUNK_SIZE_BYTES`, defaulting to `1048576`.
The GCS connector accepts `DSXCONNECTOR_CHUNK_SIZE_BYTES`; the older `CHUNK_SIZE` environment variable remains supported for compatibility.

Local July 14, 2026 result against `lg-test-01/benchmarks/1kdocs`:

| Mode | Success | MiB Read | Elapsed sec | Items/sec | MiB/sec | Avg Read ms | P95 Read ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| native, before client cache | `988/988` | `101.748` | `112.695` | `8.767` | `0.903` | `900.567` | `1248.951` |
| proxy, before pooled/threaded transport | `988/988` | `101.748` | `122.604` | `8.058` | `0.830` | `991.269` | `1568.168` |
| raw `google.cloud.storage`, one shared client | `988/988` | `101.748` | `35.177` | `28.087` | `2.892` | `278.135` | `474.666` |
| raw connector `GCSClient.open_object_stream`, one shared client | `988/988` | `101.748` | `32.792` | `30.129` | `3.103` | `257.189` | `422.796` |
| raw connector `GCSClient.get_object`, one shared client | `988/988` | `101.748` | `20.868` | `47.345` | `4.876` | `165.952` | `353.109` |
| native, cached shared client | `988/988` | `101.748` | `30.177` | `32.740` | `3.372` | `235.665` | `421.421` |
| proxy, pooled NG HTTP + threaded connector read | `988/988` | `101.748` | `29.585` | `33.395` | `3.439` | `225.665` | `392.939` |

The first native run showed only a small advantage over proxy because it constructed a new Google SDK client per item. After caching the native GCS client per process, native read throughput moved into the same range as raw shared-client GCS reads. Proxy then reached the same range after two transport fixes: pooled async HTTP from NG to the connector, and moving connector-side blocking GCS stream reads off the connector event loop. Native still has architectural advantages because it removes a process hop, but this local corpus does not show a decisive reader-only advantage once proxy is optimized.

Native chunk-size sweep, same corpus and concurrency:

| Chunk size | Success | Elapsed sec | Items/sec | MiB/sec | Avg Read ms | P95 Read ms |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `262144` | `988/988` | `31.642` | `31.225` | `3.216` | `239.863` | `588.434` |
| `1048576` | `988/988` | `30.177` | `32.740` | `3.372` | `235.665` | `421.421` |
| `4194304` | `988/988` | `28.321` | `34.885` | `3.593` | `224.644` | `423.162` |

The `1kdocs` corpus averages about `108 KiB` per object, so chunk size is not the primary lever. The `4 MiB` run was best in this local sample, but keep this configurable and retest with larger-object corpora before changing production defaults.

## Metrics To Compare

The benchmark output includes:

| Metric | Meaning |
| --- | --- |
| `elapsed_seconds` | Total observed job runtime from DSX-Connect progress. |
| `items_per_second` | End-to-end terminal item throughput. |
| `reader_elapsed_ms` | Time to acquire readable content from the selected reader. |
| `stream_read_elapsed_ms` | Time spent reading the content stream while sending to DSXA. |
| `scanner_response_wait_elapsed_ms` | DSXA request time not spent reading the stream. |
| `scanner_engine_elapsed_ms` | Scanner engine time reported by DSXA. |
| `dsxa_elapsed_ms` | Wall time for the DSXA request. |
| `queue_wait_ms` | Time between accepted work and scan-stage activity when available. |

Interpretation:

* High `reader_elapsed_ms` usually points to connector setup, connector lookup, or proxy response delay.
* High `stream_read_elapsed_ms` usually points to repository read speed, connector proxy throughput, or network.
* High `scanner_response_wait_elapsed_ms` with low stream time usually points to scanner-side queueing or DSXA response latency.
* High `queue_wait_ms` usually points to relay, RabbitMQ, worker capacity, or active item caps.

## Recommended Comparison Table

Use this table shape when comparing with 1G:

| Label | Mode | Items | Elapsed sec | Items/sec | Failures | Reader avg/p95 ms | Stream avg/p95 ms | DSXA avg/p95 ms | Engine avg/p95 ms | Notes |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 1G GCS batch | `1g-gcs-batch` | `1002` | `159` | `6.3` | `0` | | | | | historical local benchmark |
| 2G local GCS protected scope (stub scanner) | `2g-local-gcs-protected-scope-stub` | `1000` | `114.746` | `8.715` | `0` | | | | | Stub scanner isolates GCS read plus 2G workflow overhead. |

Paste the row emitted by `benchmark_v2_job.py` under the 1G row.

The stub-scanner row is not a DSXA or reader throughput measurement. The stub scanner does not open the object stream, so it is useful for isolating protected-scope enumeration, RabbitMQ dispatch, persistence, policy completion, and item finalization. In the July 14, 2026 local run, scan-stage latency averaged `77.865 ms` with `181.805 ms` p95, while queue wait averaged `57953.586 ms` with `95898.633 ms` p95. That points first at relay/queue/worker/policy workflow throughput rather than DSXA.

## k3s Lab GCS Proxy-Reader Runs

July 29, 2026 k3s lab runs used DSX-Connect `2.0.18`, GCS connector `2.0.10`, DSXA mode, protected scope `lg-test-01`, `4468` GCS objects, and the connector proxy reader.
The GCS integration runtime config was `reader.default_strategy=proxy`, with reads routed through `http://gcs-google-cloud-storage-connector/google-cloud-storage-connector/read_file`.
The DSXA `X-Custom-Metadata` field also recorded `reader:connector_proxy` and the connector read endpoint for scanned items.

| Job | Scan workers | Items | Elapsed sec | Items/sec | Data | Avg request ms | Avg read ms | Avg DSXA ms | Avg engine ms | Findings |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `job_bbab1b4ffd4746c09ad24513fcc53b6f` | `1` | `4468` | `251.927` | `17.735` | `664.2 MB` | `372.320` | `0.136` | `372.184` | `26.135` | `4139` clean, `25` malicious, `304` not scanned |
| `job_ad4b2fa555a64828b47bfbee3be24d7d` | `2` | `4468` | `177.632` | `25.153` | `664.2 MB` | `505.780` | `0.135` | `505.645` | `27.502` | `4139` clean, `25` malicious, `304` not scanned |
| `job_917518f9f78c4404bbdcc579436bae67` | `4` | `4468` | `146.206` | `30.560` | `664.2 MB` | `814.018` | `0.144` | `813.874` | `31.918` | `4139` clean, `25` malicious, `304` not scanned |

The throughput improved from one to four scan-worker replicas, but request/DSXA wait time increased as concurrency rose.
For this corpus and lab scanner, the proxy reader itself was not the visible bottleneck: average read timing stayed around `0.14 ms`, while average DSXA request timing rose from about `372 ms` to `814 ms`.

## k3s Lab GCS Proxy Versus Native Reader

July 29, 2026 k3s lab comparison runs used DSX-Connect and the GCS connector colocated in the same k3s cluster, outside GCP. Both reader strategies still read object bytes from GCS over the network; the proxy strategy adds only a local cluster hop from scan worker to connector.

| Reader | DSX-Connect | Connector | Scan workers | Items | Elapsed sec | Items/sec | Failures | Reader avg/p95 ms | Stream avg/p95 ms | DSXA avg/p95 ms | Engine avg/p95 ms | Notes |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| proxy | `2.0.18` | GCS `2.0.10` | `4` | `4468` | `146.206` | `30.560` | `0` | `0.144/-` | not captured | `813.874/-` | `31.918/-` | Connector and DSX-Connect colocated in k3s. |
| native | `2.0.20` | GCS `2.0.10` | `4` | `4468` | `142.074` | `31.448` | `0` | `108.981/395.636` | `513.114/1124.941` | `1527.596/2786.545` | `28.233/82.766` | Scan workers read GCS directly with mounted Google credentials. |

The full native run completed cleanly after the `2.0.20` policy-stage race fix: `4468/4468` completed, `0` failures, and no remaining `policy_pending` backlog.

This topology did not show a decisive native-reader throughput advantage. Native reached about `31.45 files/s` versus proxy at about `30.56 files/s`, roughly a `2.9%` gain. That is within the range where deployment shape, queue timing, scanner latency, and run-to-run variance matter more than the reader abstraction itself.

Use proxy as the default reader strategy unless a specific deployment proves native is materially better or operationally required. Proxy keeps cloud credentials with the connector and leaves scan workers generic. Native is an advanced opt-in mode for cloud-native deployments where scan workers can safely hold cloud credentials, where connector data-plane availability should not gate scans, or where benchmark evidence shows connector proxying is a bottleneck.

The next meaningful comparison is not another colocated k3s run. Run the same proxy-versus-native benchmark in GKE with Workload Identity Federation and buckets in-region or near-region. That tests the topology where native GCS reads have the clearest chance to provide operational or throughput value.

## GKE Lab GCS Proxy Versus Native Reader

July 29-30, 2026 GKE lab comparison runs used DSX-Connect `2.0.20`, GCS connector `2.0.10`, DSXA mode, protected scope `lg-test-01`, and `4` scan-worker replicas.
The cluster was `gke_se-project-388112_us-east4_gs-cluster`; the test bucket was in `US-EAST1`.
The GCS connector Kubernetes service account used Workload Identity Federation for GKE.
For native-reader testing, the scan-worker deployment also needed Google Cloud credentials, so the lab deployment was temporarily patched to run scan workers as the WIF-enabled `gcs-connector` Kubernetes service account.

| Reader | Items | Elapsed sec | Items/sec | Failures | Reader avg/p95 ms | Stream avg/p95 ms | DSXA avg/p95 ms | Engine avg/p95 ms | Notes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| proxy | `500` | `32.721` | `15.281` | `0` | `0.207/0.273` | `542.568/1056.316` | `1337.001/2544.288` | `30.946/90.378` | Scan workers stayed generic; content streamed through the GCS connector. |
| native | `500` | `35.543` | `14.068` | `0` | `114.129/531.245` | `385.058/938.958` | `1289.447/2618.976` | `32.460/106.855` | Scan workers used WIF credentials and read GCS directly. |

The GKE lab did not show a native-reader throughput advantage for this corpus.
Native reduced stream time and DSXA wall time slightly, but added measurable reader acquisition time and finished about `7.9%` slower end to end.
The larger cancelled proxy run on the same cluster also showed reader time near zero while queue wait and DSXA request latency dominated, so the first tuning focus for this topology is worker/scanner/persistence capacity, not replacing proxy reads with native reads.

Use this result to keep proxy as the default operational recommendation.
Use native only when the deployment intentionally gives scan workers cloud credentials and a benchmark in that topology shows a material improvement, or when the operator wants scans to avoid the connector data-plane hop for architectural reasons.

## Tune After Baseline

For definitions, code defaults, conservative deployment overrides, and the scope
of scan-only batching, see [throughput controls and defaults](../../operations/performance-tuning-job-comparisons.md#dsx-connect-2-throughput-controls-and-defaults).

For a measured single-worker comparison, see the [GKE scan-only tuning check](gke-scan-only-tuning-2026-12-17.md).

Take one baseline run before changing concurrency.
Then change one thing at a time:

| Knob | What it tests |
| --- | --- |
| scan worker replicas | Horizontal scan capacity. |
| `--prefetch-count` | RabbitMQ in-flight work per scan worker. |
| `--scan-batch-concurrency` | Read/scan coroutines inside scan-only worker batches. |
| policy worker `--prefetch-count` | Whether policy/finalization is serializing `scanned -> completed` transitions. For high-volume bucket scans, start at `100`. |
| relay active item cap | Whether scan workers are being starved by relay refill. |
| connector replicas | Whether connector proxy reads are the bottleneck. |
| reader strategy | Compare `proxy` with `native`. For GCS, native reads stream directly from GCS in the scan worker instead of routing content bytes through the connector. |
| DSXA scanner replicas/resources | Whether scanner capacity is the bottleneck. |

Keep each run tied to the exact values used so results remain explainable.
