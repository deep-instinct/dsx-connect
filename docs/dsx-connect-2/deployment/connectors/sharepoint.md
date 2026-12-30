# SharePoint Connector

The SharePoint connector uses Microsoft Graph for library discovery, scope enumeration, and content reads. SharePoint and OneDrive share Graph code but are separate deployments with different inventory boundaries. Tenant mode is detect-only; it does not support remediation.

!!! note "Source installation and image availability"
    The chart in the reviewed source tree (core tag `dsx-connect-v2.0.45`) is `2.0.0`; that version was not published to the OCI chart registry during the December 7 audit. This guide therefore installs from a repository checkout and requires an explicit tested image tag. The lab-tested tenant inventory image is `dsxconnect/sharepoint-connector:0.3.51-tenant-auth-20261203`. It is a lab build, not a declaration that a general SharePoint `2.0.0` release is available.

## Prerequisites and access

- A running v2 core, workers, and DSXA scanner, plus Kubernetes/Helm access.
- Network access to Microsoft identity/Graph endpoints and the DSX-Connect API.
- A checkout of core tag `dsx-connect-v2.0.45` or a reviewed later revision containing the tenant-inventory implementation, plus a tested connector image accessible to the cluster.
- A namespace-local Kubernetes Secret with the identity fields below; Graph permissions and site grants must be provisioned separately.
- Persistent storage for inventory cursor keys and monitoring checkpoints if enabling delta polling. Run one connector process/replica.

Review [Credential visibility and permissions](credential-access.md). Choose one discovery model:

| Model | Graph application access | Configuration |
| --- | --- | --- |
| Tenant search | Admin-consented `Sites.Read.All` for tenant site search and reads. | Set the SharePoint hostname; leave discovery sites empty. |
| Selected sites | Admin-consented `Sites.Selected`, plus an explicit `read` grant to each permitted site. Consent alone grants no site access. | Supply each permitted site's full URL or full Graph site ID in `DSXCONNECTOR_SP_DISCOVERY_SITES`. |

**A connector with access to only one site can work.** It starts at that configured site, then discovers its document libraries and folders. It does not need permission to enumerate unrelated sites. Microsoft [does not support `Sites.Selected` on tenant site search](https://learn.microsoft.com/en-us/graph/api/site-search?view=graph-rest-1.0), so a restricted connector cannot automatically find every site it has been granted. Provide those starting points explicitly.

A site `read` grant allows metadata/content reads; verify actual library enumeration, file reads, and delta polling with the intended identity. Do not grant write or full control merely to scan files. See Microsoft's [Selected permissions model](https://learn.microsoft.com/en-us/graph/permissions-selected-overview). The connector's supported restricted bootstrap is site-level; finer list/file grants alone may not allow its site/library discovery calls.

## Deployment

### Prepare the Secret

```bash
export NAMESPACE=dsx-connect
kubectl create namespace "$NAMESPACE" --dry-run=client -o yaml | kubectl apply -f -
kubectl create secret generic sharepoint-credentials \
  --namespace "$NAMESPACE" \
  --from-file=DSXCONNECTOR_SP_TENANT_ID=/secure/path/tenant-id \
  --from-file=DSXCONNECTOR_SP_CLIENT_ID=/secure/path/client-id \
  --from-file=DSXCONNECTOR_SP_CLIENT_SECRET=/secure/path/client-secret
```

Each file must contain only that credential field. Use your managed secret workflow for ongoing rotation; do not commit values.

### Values file

Use the local chart in `connectors/sharepoint/deploy/helm` with an explicitly selected image. Provision a Secret named `sharepoint-credentials` in the connector namespace containing `DSXCONNECTOR_SP_TENANT_ID`, `DSXCONNECTOR_SP_CLIENT_ID`, and `DSXCONNECTOR_SP_CLIENT_SECRET`. Keep values out of source control. The shared authenticator also supports other Entra authentication configurations; their identity still needs the same Graph grants.

```yaml
fullnameOverride: sharepoint-connector
image:
  tag: "<tested-image-containing-tenant-inventory>"
secrets:
  name: sharepoint-credentials
env:
  DSXCONNECTOR_REGISTER_WITH_CORE: "false"
  DSXCONNECTOR_REGISTER_WITH_CONTROL_PLANE: "true"
  DSXCONNECTOR_DSX_CONNECT_URL: "http://dsx-connect-api:8091"
  DSXCONNECTOR_PLATFORM: "sharepoint"
  DSXCONNECTOR_PLATFORM_KEY: "<tenant-id>/sharepoint"
  DSXCONNECTOR_INSTANCE_ID: "sharepoint-1"
  DSXCONNECTOR_SP_HOSTNAME: "example.sharepoint.com"
  DSXCONNECTOR_SP_INVENTORY_MODE: "tenant"
  # JSON array. Required for Sites.Selected; omit for tenant search.
  DSXCONNECTOR_SP_DISCOVERY_SITES: '["https://example.sharepoint.com/sites/Finance"]'
  DSXCONNECTOR_SP_DISCOVERY_INCLUDE_FOLDERS: "false"
  DSXCONNECTOR_ASSET: ""
  DSXCONNECTOR_SP_WEBHOOK_ENABLED: "false"
  DSXCONNECTOR_MONITOR: "false"
```

Follow the [common registration guidance](general.md) for enrollment authentication, networking, and stable integration identities. Use a separate platform key when deployments should appear as separate integrations. A platform key is a label, not an access grant.

Save the values as `sharepoint-values.yaml`. Replace `<tested-image-containing-tenant-inventory>` with an image approved for your environment; do not leave the placeholder unchanged. For a lab trial of the implementation described here, the explicit lab tag is `0.3.51-tenant-auth-20261203`.

### Install from the checkout

Run from the repository root of that reviewed checkout (not an older `main` checkout):

```bash
helm upgrade --install sharepoint ./connectors/sharepoint/deploy/helm \
  --namespace "$NAMESPACE" \
  --create-namespace \
  -f sharepoint-values.yaml
```

The `fullnameOverride` above makes the Deployment and Service `sharepoint-connector`. The chart constructs its advertised service URL. Check the rendered storage and image before applying.

## Discovery and protection

Discovery returns document-library roots grouped by site, with labels such as `Finance / Documents`. Nested folders are omitted by default; explicit folder discovery remains an opt-in compatibility setting. Canonical selectors identify the tenant, drive, and folder, avoiding collisions between libraries with the same name. File reads carry both drive and item IDs.

Discovering an asset queues no scans. In the Operator Console, select a discovered library and configure its protected scope and profile. Run a small approved detect-only scan before enabling continuous protection. A selected-site deployment follows the same workflow, with a smaller inventory.

### Discovery filters

SharePoint rules match the site URL path followed by the Graph library name, for example `sites/SupportCases/Documents`. Tenant mode skips excluded sites before listing their libraries. These are discovery selections, not permission changes. Configure `DSXCONNECTOR_DISCOVERY_FILTER` using the ordered rules in [Discovery filters](discovery-filters.md), including its source/image availability and per-connector limits.

## Monitoring

**Use delta polling, not webhooks.** Set `DSXCONNECTOR_MONITOR: "true"` to poll Graph drive deltas for enabled protected scopes in monitor mode. `DSXCONNECTOR_SP_MONITOR_INTERVAL_SECONDS` defaults to 30. Tenant mode does not use the legacy single-library webhook path and does not perform a connector-wide full scan.

The first delta checkpoint establishes a baseline without scanning historical files. Run an explicit scope scan for baseline coverage. Subsequent eligible changes enqueue scans only for matching protected folders. Delivery is at least once: retries can repeat work. Persist `DSXCONNECTOR_DATA_DIR` to retain checkpoints across restarts. Run a single connector process/replica for this monitor; distributed checkpoint ownership is not implemented.

> **Legacy webhook path.** The `SP_WEBHOOK_*` / `DSXCONNECTOR_SP_WEBHOOK_*` settings implement Microsoft Graph change-notification subscriptions for the older `configured` single-library mode. They require a publicly reachable HTTPS `notificationUrl` (Graph validates it with a handshake), subscription renewal before expiry, and lifecycle handling — operational requirements most deployments cannot satisfy. Treat this path as legacy: it is not the supported monitoring mechanism and is a candidate for removal. Re-enabling webhook-based monitoring is a serious development effort, not a configuration change; use `DSXCONNECTOR_MONITOR` delta polling instead.

Tenant remediation is disabled. The default `configured` inventory mode retains the older single-library configuration using `SP_SITE_PATH`, optional `SP_DRIVE_NAME`, and asset/filter settings; it does not provide tenant discovery. OneDrive currently retains its configured-user-drive boundary.

## Protection profile filters

Follow the [filter reference](../../../reference/filters.md) for syntax, wildcard meanings, and complete examples. Protection Profiles accept bare include selections such as `dsx-connect/*` for direct files and `dsx-connect/**` for recursive selection, as well as explicit rsync rule lists. Test and monitoring use the same matcher. `DSXCONNECTOR_FILTER` remains an independent deployment restriction.

File-selection rules belong to the assigned Protection Profile and are relative to the protected library or folder. The same profile can be reused across assets. Assignments currently copy the profile configuration: reapply an edited profile to update existing assets. Explicit profile rules override integration defaults; an empty rule string selects all otherwise eligible files.

The coordinated filtering release adds connector-side enumeration and monitor filtering using the shared rsync matcher. An optional `DSXCONNECTOR_PROTECTION_RESTRICTION` adds a separate, non-overridable deployment restriction; leave it empty unless an administrator needs that boundary. It is independent of discovery rules and the existing legacy `DSXCONNECTOR_FILTER`. Connector registration reports restrictions read-only under **Assets → Connectors → Protection filtering**, so operators can see what already limits selection.

For `Global SE / Documents`, the first label is the SharePoint site and the second is its document library (Graph drive). A library-root scope matches `dsx-connect/file.pdf` as that relative path; a scope rooted at the `dsx-connect` folder matches `file.pdf`.

See [Protection profile filters](../../operations/protection-filters.md#connector-filtering-contract) for protocol, pagination, compatibility, release availability, and rollout requirements. Older images continue to use control-plane filtering and do not gain connector-side selection from configuration alone.

## Configuration reference

Start with [General connector configuration](general.md) for the shared v2 settings and identity rules. The values below are specific to this provider.

| Setting | Purpose |
| --- | --- |
| `DSXCONNECTOR_SP_INVENTORY_MODE` | `tenant` for the library inventory workflow in this guide; default `configured` is the older single-library path. |
| `DSXCONNECTOR_SP_HOSTNAME` | SharePoint host, such as `example.sharepoint.com`. |
| `DSXCONNECTOR_SP_DISCOVERY_SITES` | JSON array of full site URLs or Graph IDs; required bootstrap for selected-site grants. |
| `DSXCONNECTOR_SP_DISCOVERY_INCLUDE_FOLDERS` | `false` selects library-root inventory; folder discovery is optional. |
| `DSXCONNECTOR_MONITOR` | Starts the protected-scope delta polling loop when `true`; scopes must also be enabled and in monitor mode. |
| `DSXCONNECTOR_PROTECTION_RESTRICTION` | Optional additional rsync-style protection restriction in images implementing the filtering contract; paths are relative to each protected scope. |
| `DSXCONNECTOR_SP_MONITOR_INTERVAL_SECONDS` | Polling interval; default 30 seconds. |
| `dataVolume.existingClaim` | Existing PVC retaining `/app/data`; review storage class/access mode. |

## Verification

```bash
kubectl rollout status deployment/sharepoint-connector -n "$NAMESPACE" --timeout=120s
kubectl logs deployment/sharepoint-connector -n "$NAMESPACE" --tail=100
```

1. Confirm the expected image and registration under **Assets > Connectors**.
2. Verify only intended sites/libraries are visible for the chosen identity.
3. Assign a detect-only profile to a small library scope and run an approved file through **Start Full Scan**.
4. Confirm the correct target, content read, and completed verdict in **Scan Results**.
5. If monitoring is enabled, let its baseline establish, then create or modify a harmless file and verify a new completed monitor job.

Tenant search, library/folder discovery, and drive resolution have been exercised against live SharePoint metadata. Explicit-site discovery and boundary checks have automated tests. A deployment using actual `Sites.Selected` grants still needs an end-to-end permission test; broad lab credentials do not prove restricted-grant behavior. Content scans and monitoring should be validated on an approved selected test scope before production use.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Image or chart not found | Use the local chart and a real image tag; source version is not proof of publication. |
| Site search denied | Selected-site identities need explicit site bootstrap; tenant search requires its documented permission. |
| Consent succeeds but no site access | `Sites.Selected` also needs a site grant. |
| No new monitor jobs | Deployment flag, enabled monitor-mode scope, baseline, Graph permissions, and checkpoint persistence. |
| History not scanned at monitor startup | Expected: run a separate baseline scan. |
| Remediation unavailable | Tenant mode intentionally disables it. |

## Upgrade and removal

Upgrade using the same reviewed local-chart/image workflow. Preserve the identity, platform key, and checkpoint PVC. Reconcile lab-only mounts or image overrides deliberately; a chart version bump alone does not establish capability parity.

```bash
helm uninstall sharepoint -n "$NAMESPACE"
```

Review PVC retention before removal. Uninstalling stops polling but does not cancel already queued jobs or erase core history.
