# SharePoint Connector

The SharePoint connector uses Microsoft Graph to discover document libraries and folders, enumerate files, and proxy content reads to DSX-Connect. SharePoint and OneDrive share Graph implementation code but remain separate connector deployments and platforms.

The tenant inventory and protected-scope polling implementation is deployed in the lab as `dsxconnect/sharepoint-connector:0.3.51-tenant-auth-20261203`. Older images may not contain these changes. See the [lab deployment verification](../../handoffs/2026-12-03-sharepoint-tenant-deployment.md) for the tested scope and outstanding checks. Tenant mode is detect-only. Console user RBAC is not implemented.

## Credential visibility and permissions

Review [Credential visibility and permissions](credential-access.md). Choose one discovery model:

| Model | Graph application access | Configuration |
| --- | --- | --- |
| Tenant search | Admin-consented `Sites.Read.All` for tenant site search and reads. | Set the SharePoint hostname; leave discovery sites empty. |
| Selected sites | Admin-consented `Sites.Selected`, plus an explicit `read` grant to each permitted site. Consent alone grants no site access. | Supply each permitted site's full URL or full Graph site ID in `DSXCONNECTOR_SP_DISCOVERY_SITES`. |

**A connector with access to only one site can work.** It starts at that configured site, then discovers its document libraries and folders. It does not need permission to enumerate unrelated sites. Microsoft [does not support `Sites.Selected` on tenant site search](https://learn.microsoft.com/en-us/graph/api/site-search?view=graph-rest-1.0), so a restricted connector cannot automatically find every site it has been granted. Provide those starting points explicitly.

A site `read` grant allows metadata/content reads; verify actual library enumeration, file reads, and delta polling with the intended identity. Do not grant write or full control merely to scan files. See Microsoft's [Selected permissions model](https://learn.microsoft.com/en-us/graph/permissions-selected-overview). The connector's supported restricted bootstrap is site-level; finer list/file grants alone may not allow its site/library discovery calls.

## Tenant inventory values

Use the SharePoint chart in `connectors/sharepoint/deploy/helm` with a rebuilt image. Provision a Secret named `sharepoint-credentials` in the connector namespace containing `DSXCONNECTOR_SP_TENANT_ID`, `DSXCONNECTOR_SP_CLIENT_ID`, and `DSXCONNECTOR_SP_CLIENT_SECRET`. Keep values out of source control. The shared authenticator also supports other Entra authentication configurations; their identity still needs the same Graph grants.

```yaml
image:
  tag: "<tested-image-containing-tenant-inventory>"
secrets:
  name: sharepoint-credentials
env:
  DSXCONNECTOR_REGISTER_WITH_CORE: "false"
  DSXCONNECTOR_REGISTER_WITH_CONTROL_PLANE: "true"
  DSXCONNECTOR_DSX_CONNECT_URL: "http://dsx-connect-api:8091"
  DSXCONNECTOR_DSX_CONNECT_V2_URL: "http://dsx-connect-api:8091"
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

Follow the [common registration guidance](index.md#dsx-connect-2-registration) for enrollment authentication, networking, and stable integration identities. Use a separate platform key when deployments should appear as separate integrations. A platform key is a label, not an access grant.

## Select protection in the console

Discovery returns document-library roots grouped by site, with labels such as `Finance / Documents`. Nested folders are omitted by default; explicit folder discovery remains an opt-in compatibility setting. Canonical selectors identify the tenant, drive, and folder, avoiding collisions between libraries with the same name. File reads carry both drive and item IDs.

Discovering an asset queues no scans. In the Operator Console, select a discovered library and configure its protected scope and profile. Run a small approved detect-only scan before enabling continuous protection. A selected-site deployment follows the same workflow, with a smaller inventory.

## Monitoring and operational limits

Set `DSXCONNECTOR_MONITOR: "true"` to poll Graph drive deltas for enabled protected scopes in monitor mode. `DSXCONNECTOR_SP_MONITOR_INTERVAL_SECONDS` defaults to 30. Tenant mode does not use the legacy single-library webhook path and does not perform a connector-wide full scan.

The first delta checkpoint establishes a baseline without scanning historical files. Run an explicit scope scan for baseline coverage. Subsequent eligible changes enqueue scans only for matching protected folders. Delivery is at least once: retries can repeat work. Persist `DSXCONNECTOR_DATA_DIR` to retain checkpoints across restarts. Run a single connector process/replica for this monitor; distributed checkpoint ownership is not implemented.

Tenant remediation is disabled. The default `configured` inventory mode retains the older single-library configuration using `SP_SITE_PATH`, optional `SP_DRIVE_NAME`, and asset/filter settings; it does not provide tenant discovery. OneDrive currently retains its configured-user-drive boundary.

## Validation status

Tenant search, library/folder discovery, and drive resolution have been exercised against live SharePoint metadata. Explicit-site discovery and boundary checks have automated tests. A deployment using actual `Sites.Selected` grants still needs an end-to-end permission test; broad lab credentials do not prove restricted-grant behavior. Content scans and monitoring should be validated on an approved selected test scope before production use.

## Deployment discovery filters

SharePoint rules match the site URL path followed by the Graph library name, for example `sites/SupportCases/Documents`. Tenant mode skips excluded sites before listing their libraries. These are discovery selections, not permission changes. Configure `DSXCONNECTOR_DISCOVERY_FILTER` using the ordered rules in [Discovery filters](discovery-filters.md), including its source/image availability and per-connector limits.
