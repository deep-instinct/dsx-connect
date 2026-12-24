# GCS monitoring validation

Validated in the lab on December 7, 2026 using a harmless 72-byte text file uploaded directly to GCS. No manual scan was submitted and no monitoring configuration or permissions were changed.

## Evidence

- Bucket: `lg-test-01`.
- Object: `monitor-validation/20261207T201211Z-8694aec8.txt`.
- Generation: `1796674331457692`.
- Upload: approximately `20:12:11 UTC`.
- Connector Pub/Sub enqueue: `20:12:14.247 UTC`.
- Job: `job_e13db3c7f3f3495583a8bd9481a8dd1b`, source `connector_monitor`, state `completed` at `20:12:15.329 UTC`.
- Item: `job_item_0fe85ce1ff9648d8b259e0c2c6fbf19c`.
- Scope: `scope_lab_gcs_gateway`, display name `GCS Lab Destination`, selector `lg-test-01`, mode `monitor`.
- Actual scanner source: `dsxa`, transport `binary_stream`, 72 bytes, verdict `Benign`.
- DSXA scan GUID: `37beec84eec54dd98d7c5c7b9ce60ac1`.
- Scan and policy stages completed; remediation skipped for `benign_verdict`. The source test file was left in the bucket for review.

This establishes one real upload through bucket notification, Pub/Sub consumption, connector submission, content read, DSXA analysis, and terminal job state. It does not establish malicious-file remediation, filter behavior, recovery after interruption, duplicate handling, sustained throughput, or coverage of other buckets.

## Configuration observations and follow-up

- GCS deployment has monitoring enabled and its configured asset is `lg-test-01`.
- Pub/Sub uses project `se-project-388112`, subscription `gcs-events-dsx-connector`; the bucket notification targets topic `gcs-object-events`.
- The connector identity cannot inspect subscription metadata (`pubsub.subscriptions.get` denied), but the successful event proves consumption for this test. No additional IAM access was granted.
- Several other scopes are in monitor mode in the console. This connector's current configured-bucket event filter does not establish coverage for those buckets; validate/deploy their event paths separately.
- The selected scope contains gateway configuration but no assigned `policy_id`; the benign result does not validate protection-profile remediation behavior.
- Live scan deployment has one replica, prefetch 1 and scan-batch concurrency 1. Job runtime metadata reports `scanWorkerReplicas: 4`, inconsistent with the live deployment; correct the reporting source separately.
