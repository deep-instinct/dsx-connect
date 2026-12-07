# Shared authentication pilot — 2026-12-03

AWS S3, GCS, and Azure Blob were migrated to shared SDK authentication adapters,
published to Docker Hub, and deployed in the `dsx-connect` namespace on `k3s-uslab`.
Their existing credential methods and repository permissions were retained. This
validates the shared authentication layer, not a conversion to new WIF trust setups.

| Connector | Image tag | Helm release / revision | Verified scan job | DSXA verdict |
| --- | --- | --- | --- | --- |
| AWS S3 | `dsxconnect/aws-s3-connector:2.0.0-auth-pilot-20261203` | `s3` / 5 | `job_423b5a055a824b05bec3030fb92f8a11` | Benign |
| GCS | `dsxconnect/google-cloud-storage-connector:2.0.12-auth-pilot-20261203` | `gcs` / 19 | `job_73be335f50534583bc722489a8ed2704` | Malicious |
| Azure Blob | `dsxconnect/azure-blob-storage-connector:2.0.2-auth-pilot-20261203` | `azure-blob` / 11 | `job_8c8c75b79d334340a1374d6ac7723bb6` | Benign |

All three pilot pods were Ready, actively registered with their pilot versions,
and reported successful repository checks. Each verified job used
`reader=connector_proxy`, `source=dsxa`, and completed with no errors and remediation
skipped. Existing integration-level policies were empty, providing default detect-only
behavior for these unscoped pilot jobs. No protected-scope policies were changed.

The GCS and Azure samples were existing repository objects. The final S3 check used
a uniquely named 54-byte benign temporary text file, removed after completion. An
initial S3 corpus document was reported as corrupted by DSXA; that was not treated
as a successful scanner verdict.

## Configuration fixes discovered during validation

- GCS's old `REGISTER_WITH_NG_CONTROL_PLANE`, `DSX_CONNECT_NG_URL`, `NG_PLATFORM`,
  and `NG_PLATFORM_KEY` environment settings no longer enabled registration. Current
  names were added through Helm: `REGISTER_WITH_CONTROL_PLANE`, `DSX_CONNECT_V2_URL`,
  `PLATFORM`, and `PLATFORM_KEY` (all prefixed `DSXCONNECTOR_`). Instance `gcs-local-1`
  and platform key `demo-project` were retained. Its heartbeat recovered.
- Scan workers still sent global protected entity `65`, from the previous DSXA
  management environment. The new console rejected it. A direct scan succeeded
  without the optional header. `DSX_CONNECT_V2_SCANNER__PROTECTED_ENTITY` was removed
  from the scan Deployment, and all four scan workers rolled out successfully.
- **The protected-entity correction is a runtime Deployment change.** Helm release
  values still contain the old default. Merge
  `deploy/lab/dsx-connect-new-console-values.yaml` with `--reuse-values` on the next
  DSX-Connect Helm upgrade so the obsolete value is not restored. The control-plane
  release was not upgraded during this connector pilot. Other explicit application,
  integration or scope bindings must refer to valid entities in the new console.

## Validation

74 focused SDK/authentication/connector tests passed before rollout. Built-image
live tests also listed repository objects and read 64-byte samples for all three
providers before deployment. Existing credential references were preserved by Helm
`--reuse-values`; no credentials are included in this handoff.
