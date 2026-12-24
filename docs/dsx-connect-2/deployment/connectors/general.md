# General Connector Configuration

All connectors share registration, identity, networking, and transport settings. Start here, then use the provider's deployment guide for credentials, repository scope, monitoring, and chart-specific values. The settings below describe the reviewed v2 connector framework; pin a chart/image that supports them.

## Recommended DSX-Connect 2 configuration

For a connector deployed with DSX-Connect 2, explicitly disable legacy registration and enable control-plane registration:

```yaml
env:
  LOG_LEVEL: "info"
  DSXCONNECTOR_REGISTER_WITH_CORE: "false"
  DSXCONNECTOR_REGISTER_WITH_CONTROL_PLANE: "true"
  DSXCONNECTOR_DSX_CONNECT_URL: "http://dsx-connect-api:8091"
  DSXCONNECTOR_INSTANCE_ID: "s3-prod-1"
  DSXCONNECTOR_PLATFORM: "s3"
  DSXCONNECTOR_PLATFORM_KEY: "aws-123456789012"

# AWS chart example only; other connectors use different credential values.
secrets:
  name: aws-credentials
```

This is a Helm values fragment for the AWS example, not a complete installation or a universal credentials schema. Under `env`, quote booleans and other environment values as strings. The chart projects these values into the connector process; outside Helm, use the environment variable names without the `env.` prefix.

`secrets.name` references an existing Kubernetes Secret in the connector's namespace. It does not contain the secret value. Each chart defines its own credential keys and identity options: GCS, for example, uses `gcp.credentialsSecretName` for a JSON key or ADC/workload identity instead. Follow the provider guide and [Credential visibility and permissions](credential-access.md).

## Legacy core versus v2 control plane

Despite its name, `DSXCONNECTOR_REGISTER_WITH_CORE` does **not** mean “register with whichever DSX-Connect API I deployed.” It enables the **DSX-Connect 1.x legacy registration path**. `DSXCONNECTOR_REGISTER_WITH_CONTROL_PLANE` enables **DSX-Connect 2 registration and heartbeats**.

| Deployment mode | `REGISTER_WITH_CORE` | `REGISTER_WITH_CONTROL_PLANE` | Result |
| --- | --- | --- | --- |
| DSX-Connect 2 | `"false"` | `"true"` | Register with the v2 control plane. Use this for these deployment guides. |
| Legacy DSX-Connect 1.x | `"true"` | `"false"` | Use the legacy core path. |
| Both enabled | `"true"` | `"true"` | Attempt both registration paths; not a fallback or automatic version selection. |
| Neither enabled | `"false"` | `"false"` | No self-registration or registration heartbeats to either control plane. |

Use the full `DSXCONNECTOR_` prefix for these variables. Framework defaults remain legacy-oriented (`REGISTER_WITH_CORE=true`, `REGISTER_WITH_CONTROL_PLANE=false`); do not rely on omitted flags to select v2. Enabling both is not the recommended v2 configuration: failure of either enabled registration path is reported as registration failure. The flags also affect connector-originated scan submission: the v2 batch path is selected when control-plane registration is enabled and legacy core registration is disabled. Enabling both does not mirror scans into both systems. These flags do not configure repository authentication or permissions.

## API addresses and connectivity

| Environment variable | What to set for v2 |
| --- | --- |
| `DSXCONNECTOR_DSX_CONNECT_URL` | Base DSX-Connect API URL, such as `http://dsx-connect-api:8091`. Used for registration, heartbeats, protected-scope lookups, and connector-originated scan submission. |
| `DSXCONNECTOR_CONNECTOR_URL` | Connector base address advertised back to DSX-Connect. The charts normally construct it from the connector Service and port. It must be reachable from the control plane and scan workers. |

Use API base URLs, without an `/api/v1` suffix. The example assumes the standard `dsx-connect-api` Service in the same namespace. For another namespace, use its qualified Service address, for example `http://dsx-connect-api.dsx-connect.svc.cluster.local:8091`. Use your configured HTTPS endpoint and trust settings where required. A pod's `localhost` cannot address another pod.

Verify both directions: connector to API for registration, heartbeats, and job submission; control plane/workers to the advertised connector URL for supported discovery, enumeration, reads, and remediation. Registration alone does not prove reverse connectivity.

## Instance identity and integration grouping

| Environment variable | Meaning and choice |
| --- | --- |
| `DSXCONNECTOR_INSTANCE_ID` | Identity of one running connector instance, such as `s3-prod-1`. Keep it stable for an intentional single-instance deployment. Changing it creates a separate instance record; do not share one fixed ID across concurrently running replicas. If omitted, the framework uses the connector name plus `POD_UID` or `HOSTNAME` when available, then falls back to its runtime UUID. |
| `DSXCONNECTOR_PLATFORM` | Adapter identifier, such as `s3` or `filesystem`. Use the value for your connector in the table below, not a display name, Helm release name, or account ID. |
| `DSXCONNECTOR_PLATFORM_KEY` | Stable operator-chosen boundary represented by the connector, such as an account, project, tenant, or mounted filesystem. It is a grouping label, not a credential, discovery query, asset selection, or authorization grant. |
| `DSXCONNECTOR_INTEGRATION_ID` | Optional existing v2 integration ID. Usually omit this and let registration find or create the integration by platform and platform key. If supplied, the existing integration must match both values. |
| `DSXCONNECTOR_DISPLAY_NAME` | Optional human-readable display name sent during registration. This does not replace the platform, platform key, or instance identity. |

By default, instances with the same **platform and platform key** register into one integration. Choose a different key for independently managed repository boundaries. Only group instances that can serve the intended integration's repository scope; sharing a key does not combine their credentials or grant either instance access to the other's data. The key is not an access-control boundary for console users.

Avoid changing the key casually: without an explicit integration ID, a new platform/key pair creates another integration rather than renaming the previous one. If omitted, the framework falls back to `DSXCONNECTOR_ASSET`, then the connector name. Set it explicitly so unrelated deployments are not accidentally grouped.

### Values by connector

| Connector | `DSXCONNECTOR_PLATFORM` | Example `DSXCONNECTOR_PLATFORM_KEY` and represented boundary |
| --- | --- | --- |
| Atlassian Jira | `jira` | `example.atlassian.net` for the Jira site represented by this deployment. |
| AWS S3 | `s3` | `aws-123456789012` for an account; use a distinct stable label for another environment or S3-compatible endpoint. |
| Azure Blob Storage | `azure_blob_storage` | `example-storage-account` for the configured storage account boundary. |
| Filesystem | `filesystem` | `prod-cluster-a/shared-documents` for the mounted repository. Distinguish different mounts or hosts when their contents differ. |
| Google Cloud Storage | `gcs` | `projects/example-project`, `folders/1234567890`, or `organizations/1234567890`, according to the intended discovery boundary. This does not configure the GCS discovery scope. |
| SharePoint | `sharepoint` | `<tenant-id>/sharepoint`, or a distinct label for a separately managed set of selected sites. This does not configure Graph permissions or site selection. |

For example, a filesystem connector uses `PLATFORM=filesystem`; its platform key should identify the mounted repository rather than copy the AWS account example. Two mounts on one cluster can require different keys. Conversely, replicas serving the same mounted repository can share the key while using distinct instance IDs.

OneDrive, M365 Mail, and Salesforce have framework identifiers (`onedrive`, `m365_mail`, `salesforce`), but an identifier alone does not establish verified v2 deployment support. See the [connector overview](index.md) for version and release scope.

## Other shared settings and v2 policy ownership

| Setting | Guidance |
| --- | --- |
| `LOG_LEVEL` | Process logging level, for example `"info"`; this variable has no `DSXCONNECTOR_` prefix. |
| `DSXCONNECTOR_DISCOVERY_FILTER` | Ordered rules limiting the accessible assets returned by discovery. See [Discovery filters](discovery-filters.md) for image availability and provider-specific path semantics. |
| `DSXCONNECTOR_ASSET` | Provider-specific configured root/bucket/prefix or discovery seed. It is not a universal v2 protection selector; consult the provider guide. |
| `DSXCONNECTOR_FILTER` | Legacy connector filter whose grouped include/exclude semantics differ from the newer ordered v2 rules. Do not substitute it for a protection profile filter. |
| `DSXCONNECTOR_ITEM_ACTION` and `DSXCONNECTOR_ITEM_ACTION_MOVE_METAINFO` | Legacy remediation defaults. In v2, protection profiles send the requested action; connector defaults are used when no action is requested. A move destination must still be configured correctly. |
| Monitoring settings | Provider-specific; there is no universal switch that creates every provider's event subscriptions. Review the connector's monitoring instructions and validate event delivery. |

In v2, discover assets, assign protection profiles, and select protected scopes in the console/API. Profiles own [protection filters](../../operations/protection-filters.md). Repository permissions determine what is accessible; discovery filters determine what is returned; protection settings determine the selected scan policy. None is replaced by a platform key or successful registration.

## Authentication and verification

Registration flags and API addresses do not authenticate a connector. Configure repository credentials separately from connector-to-DSX-Connect authentication. Where the deployment requires enrollment-token authentication, provide `DSXCONNECT_ENROLLMENT_TOKEN` through the chart's supported Secret/environment injection mechanism; never commit the token in a values file. Shared HTTP authenticator options depend on the deployed image and server configuration. See [Core deployment](../kubernetes.md) for the server's security configuration.

After rollout, verify registration and heartbeats, repository discovery, and a small detect-only scan. Validate monitoring and remediation separately when required. Follow [Operating connectors and scans](../../operations/connectors-and-scans.md) for protection and scan operations.
