# SharePoint tenant discovery lab deployment — December 3, 2026

Deployed Helm release `sharepoint`, revision 1, into `k3s-uslab` / namespace `dsx-connect`. Deployment/service: `sharepoint-connector`.

- Image: `dsxconnect/sharepoint-connector:0.3.51-tenant-auth-20261203`
- Registry digest: `sha256:14326576c579a1cc7a0e0ca07b80e31a32c1a6e9fadfe8759f4c160433fed65a`
- Instance: `sharepoint-lab-1`
- Integration: `int_5635f35f6d9d4c11a4d9c4d879aeec89`
- Host: `5dh.sharepoint.com`; tenant inventory mode, no explicit discovery-site restriction.
- Credentials: Kubernetes Secret `sharepoint-credentials`; no credential values are stored in this report or deployment values.
- Configuration: `deploy/lab/sharepoint-tenant-values.yaml` and `deploy/lab/sharepoint-data-pvc.yaml`.
- Persistent data: PVC `sharepoint-connector-data`; chart supports an existing claim and sets filesystem group 1000 for its non-root process.

## Verification

Helm installation completed successfully. Container import passed using the deployed v2 registration/data directory settings. Live console API asset discovery returned success, document-library and nested-folder labels, and a continuation cursor. Sample: `Support Cases / Documents`, `Support Cases / Documents / Brian`, and `Support Cases / Documents / Brian/WORX Migration`.

The integration advertises discovery, enumeration, reads, and monitoring; remediation is false. At deployment verification there were **zero protected scopes**. No real tenant file contents were downloaded or submitted for scanning as part of this deployment.

Monitoring is configured on but only polls drives associated with enabled protected monitor scopes. Initial delta checkpoints do not enqueue historical content. Select an approved test library/folder in the console, run an explicit baseline scan, then validate monitoring with a test change. Single process/replica is required until checkpoint ownership is coordinated.

Restricted discovery supports explicit site URLs/full Graph IDs and has automated coverage. Live testing used the supplied lab identity; an actual `Sites.Selected` identity with explicit site read grants still needs end-to-end validation. Discovery success does not prove every content read or monitoring operation.

## Documentation

Added SharePoint and credential visibility/permissions under Deployment > Connectors, with links from all existing connector guides. MkDocs serves locally at `http://127.0.0.1:8000/`. The build succeeds with existing warnings elsewhere in the documentation.
