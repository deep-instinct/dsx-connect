# Filesystem Connector

See [Credential visibility and permissions](credential-access.md) for discovery, content-read, monitoring, and remediation access requirements.

The Filesystem connector scans files from a mounted filesystem.

In Kubernetes, the behavior of this connector is determined by the storage backend used for the mounted volume.

Unlike cloud connectors, the Filesystem connector requires a filesystem volume mounted into the container at:

```text
/app/scan_folder
```

The connector scans this internal directory.

---

## Prerequisites and access

A running v2 core, workers, and DSXA; Kubernetes/Helm access; and a mounted filesystem with traversal/list/read permissions. Remediation additionally needs write/delete permissions and a writable destination. Review [credential access](credential-access.md), [resource sizing](../resource-recommendations.md), and [storage setup](filesystem-storage.md).

## Deployment

```bash
export NAMESPACE=dsx-connect
export FILESYSTEM_VERSION=2.0.8
kubectl create namespace "$NAMESPACE" --dry-run=client -o yaml | kubectl apply -f -
```

The following steps assume the PVC has been prepared and mount it into the connector.

### Prepare storage

Use an existing PVC exposing the intended data, or follow [Filesystem storage setup](filesystem-storage.md) for NFS, SMB, local hostPath, or EFS examples. New dynamically provisioned storage is empty; it does not automatically expose an existing share. The examples below assume `dsxconnect-scan-pvc` exists in `dsx-connect` and the connector UID/GID can traverse and read it.

### Install

=== "Quick Install"

    Minimal install using Helm CLI overrides.

    ```bash
    export NAMESPACE=dsx-connect
    export FILESYSTEM_VERSION=2.0.8

    helm upgrade --install filesystem \
      oci://registry-1.docker.io/dsxconnect/filesystem-connector-chart \
      --version "$FILESYSTEM_VERSION" \
      --namespace "$NAMESPACE" \
      --create-namespace \
      --set scanVolume.enabled=true \
      --set scanVolume.existingClaim=dsxconnect-scan-pvc \
      --set scanVolume.mountPath=/app/scan_folder \
      --set-string env.DSXCONNECTOR_REGISTER_WITH_CORE=false \
      --set-string env.DSXCONNECTOR_REGISTER_WITH_CONTROL_PLANE=true \
      --set-string env.DSXCONNECTOR_DSX_CONNECT_URL=http://dsx-connect-api:8091 \
      --set-string env.DSXCONNECTOR_DSX_CONNECT_V2_URL=http://dsx-connect-api:8091 \
      --set-string env.DSXCONNECTOR_INSTANCE_ID=filesystem-local-1 \
      --set-string env.DSXCONNECTOR_PLATFORM=filesystem \
      --set-string env.DSXCONNECTOR_PLATFORM_KEY=local-kubernetes \
      --set-string env.DSXCONNECTOR_ASSET=/app/scan_folder \
      --set-string env.DSXCONNECTOR_ITEM_ACTION=nothing
    ```

    !!! note "Defaults"
        `scanVolume.mountPath` and `env.DSXCONNECTOR_ASSET` both default to `/app/scan_folder`.
        This example sets them explicitly for clarity.

=== "values.yaml Install"

    Use a values file when deploying in production or GitOps workflows.

    First, pull the chart:

    ```bash
    helm pull oci://registry-1.docker.io/dsxconnect/filesystem-connector-chart \
      --version "$FILESYSTEM_VERSION" \
      --untar
    ```

    Copy the DSX-Connect 2 lab example values file from the pulled chart and edit it for the target storage:

    ```bash
    cp filesystem-connector-chart/examples/values-lab.example.yaml \
      filesystem-connector-values.yaml
    ```

    Relevant DSX-Connect 2 values:

    ```yaml
    env:
      DSXCONNECTOR_REGISTER_WITH_CORE: "false"
      DSXCONNECTOR_REGISTER_WITH_CONTROL_PLANE: "true"
      DSXCONNECTOR_DSX_CONNECT_URL: "http://dsx-connect-api:8091"
      DSXCONNECTOR_DSX_CONNECT_V2_URL: "http://dsx-connect-api:8091"
      DSXCONNECTOR_INSTANCE_ID: "filesystem-local-1"
      DSXCONNECTOR_PLATFORM: "filesystem"
      DSXCONNECTOR_PLATFORM_KEY: "local-kubernetes"
      DSXCONNECTOR_ASSET: "/app/scan_folder"
      DSXCONNECTOR_ITEM_ACTION: "nothing"
      DSXCONNECTOR_ITEM_ACTION_MOVE_METAINFO: "/app/quarantine"
      DSXCONNECTOR_MONITOR: "false"
      DSXCONNECTOR_MONITOR_FORCE_POLLING: "false"

    scanVolume:
      enabled: true
      mountPath: "/app/scan_folder"
      existingClaim: "dsxconnect-scan-pvc"
    ```

    If you use `DSXCONNECTOR_ITEM_ACTION=move`, also configure quarantine storage and path alignment:

    ```yaml
    quarantineVolume:
      enabled: true
      existingClaim: dsxconnect-quarantine-pvc
      mountPath: /app/quarantine

    env:
      DSXCONNECTOR_ITEM_ACTION: "move"
      DSXCONNECTOR_ITEM_ACTION_MOVE_METAINFO: "/app/quarantine"
    ```

    Install the released chart:

    ```bash
    helm upgrade --install filesystem \
      oci://registry-1.docker.io/dsxconnect/filesystem-connector-chart \
      --version "$FILESYSTEM_VERSION" \
      --namespace "$NAMESPACE" \
      --create-namespace \
      -f filesystem-connector-values.yaml
    ```

## Discovery and protection

### Baseline coverage

A full scan enumerates a live repository; it is not a point-in-time snapshot. Start with a small detect-only scan, inspect its completed results, then configure and validate the adapter's monitoring path. A discovery row or queued event alone does not prove content has been scanned.

### How the Mounted Root Appears in the UI

For Kubernetes deployments, `scanVolume.*` selects the real storage and `DSXCONNECTOR_ASSET` selects the in-container path where that storage is visible.

Example:

```yaml
scanVolume:
  enabled: true
  hostPath: /var/dsx-connect-2-test
  mountPath: /app/scan_folder

env:
  DSXCONNECTOR_ASSET: /app/scan_folder
```

In this example, files from the k3s node path `/var/dsx-connect-2-test` appear inside the connector pod at `/app/scan_folder`.
The connector reads and scans the in-container path.

In the Operator Console under **Assets > Protected Assets**:

The configured root is `/app/scan_folder`; discovery can also return first-level child directories under it. `configured_asset` and `inventory_enumeration` are API discovery sources, not controls in the current console. Use the connector and asset-name filters to find the intended root or directory.

If the mounted root contains:

```text
/app/scan_folder/
  finance/
  legal/
  engineering/
  readme.txt
```

inventory enumeration returns `finance`, `legal`, and `engineering` as candidate protection folders.
Files directly under the root are scan objects, not protection assets, so `readme.txt` is not listed as an asset.

### `DSXCONNECTOR_ITEM_ACTION_MOVE_METAINFO`

If using `move`, this path must exist inside the connector container.

Example:

```bash
DSXCONNECTOR_ITEM_ACTION_MOVE_METAINFO=/app/quarantine
```

Required pattern:

* Configure destination storage with `quarantineVolume.existingClaim` or `quarantineVolume.hostPath`.
* Keep `env.DSXCONNECTOR_ITEM_ACTION_MOVE_METAINFO` aligned to `quarantineVolume.mountPath`, default `/app/quarantine`.

### DSX-Connect 2 Registration

| Key | Description |
| --- | --- |
| `env.DSXCONNECTOR_REGISTER_WITH_CONTROL_PLANE` | Must be `"true"` for DSX-Connect 2 registration. |
| `env.DSXCONNECTOR_REGISTER_WITH_CORE` | Usually `"false"` for DSX-Connect 2-only deployments. |
| `env.DSXCONNECTOR_DSX_CONNECT_V2_URL` | DSX-Connect 2 API URL. In-cluster default is `http://dsx-connect-api:8091`. |
| `env.DSXCONNECTOR_INSTANCE_ID` | Stable connector instance ID. |
| `env.DSXCONNECTOR_PLATFORM` | Use `"filesystem"`. |
| `env.DSXCONNECTOR_PLATFORM_KEY` | Host, cluster, tenant, or other boundary represented by this connector. |

### Operate protected assets

After deployment, follow [Operating connectors and scans](../../operations/connectors-and-scans.md) for discovery, protection profiles, object-count previews, the console submission limit, and View/Cancel controls. Connector lifecycle and monitoring settings remain managed through Helm/GitOps.

### Deployment discovery filters

Rules match directory paths relative to the mounted root. The root has an empty path; `/private/***` hides the immediate `private` directory. This does not change file walking or monitoring. Configure `DSXCONNECTOR_DISCOVERY_FILTER` using the ordered rules in [Discovery filters](discovery-filters.md), including its source/image availability and per-connector limits.

## Monitoring

### Monitoring Settings

The watcher observes the configured filesystem root. Its callbacks submit detected changes; they do not fetch the console's per-scope monitoring state before each event. Use the deployment monitoring flag/root/filter to control this event source, and validate a test change before relying on coverage. Stopping monitoring does not cancel queued work.

### `DSXCONNECTOR_MONITOR`

Enable or disable continuous monitoring mode.

```bash
DSXCONNECTOR_MONITOR=true
```

### `DSXCONNECTOR_MONITOR_FORCE_POLLING`

Force polling when filesystem notification events are unreliable, which is common on some network filesystems.

```bash
DSXCONNECTOR_MONITOR_FORCE_POLLING=true
```

### `DSXCONNECTOR_MONITOR_POLL_INTERVAL_MS`

Polling interval in milliseconds when force polling is enabled.

```bash
DSXCONNECTOR_MONITOR_POLL_INTERVAL_MS=1000
```

## Configuration reference

### Required Settings

### `DSXCONNECTOR_ASSET`

Defines the root directory that the connector scans.

Example:

```bash
DSXCONNECTOR_ASSET=/app/scan_folder
```

This is the mounted path inside the container in both Kubernetes and container-based deployments; it is not a host path or PVC name.

!!! note "Kubernetes Filesystem Special Case"
    This is one of the few deployment cases where you should usually leave `DSXCONNECTOR_ASSET` aligned to the chart's mount path.

    The filesystem connector must read files by an actual in-container filesystem path.
    In Kubernetes, that path is determined by the volume mount.
    The real scan source is configured with `scanVolume.*`, not by changing `DSXCONNECTOR_ASSET` to a PVC name.

Required pattern:

* Configure source storage with `scanVolume.existingClaim` or `scanVolume.hostPath`.
* Keep `env.DSXCONNECTOR_ASSET` aligned to the mounted path, default `/app/scan_folder`.

### Scaling Considerations

Even with shared RWX storage:

* Multiple replicas scanning the same root can duplicate enumeration.
* Large datasets should be partitioned across assets.

## Verification

### Verify Registration

Check the connector pod:

```bash
kubectl get pods -n dsx-connect
kubectl logs -n dsx-connect deploy/filesystem-filesystem-connector
```

Open the Operator Console:

```text
http://127.0.0.1:8091/api/v1/ui/
```

The connector should appear under **Assets > Connectors**.
When the connector stops heartbeating, the console shows it as offline after its lease expires.

1. Check the rollout, logs, expected connector identity, and registration under **Assets > Connectors**.
2. Discover the intended bucket/folder and confirm the credential or mount boundary.
3. Protect a small asset with a detect-only profile and run **Start Full Scan**.
4. Verify its target, file reads, completed job, and findings in **Scan Results**.
5. For monitoring, create or modify one harmless test file inside the configured event boundary and verify a new completed job. Review the adapter-specific monitoring limits above.

## Troubleshooting

### Common Issues

| Symptom | Likely cause | Check |
| --- | --- | --- |
| Connector pod is `ImagePullBackOff` | Cluster cannot pull the image | Verify registry, tag, pull secret, and `image.pullPolicy` |
| Filesystem pod has `FailedMount` | PVC, hostPath, or storage class is wrong | `kubectl describe pod -n dsx-connect` |
| Connector starts but does not register | Control plane URL is wrong or API is unavailable | Check `DSXCONNECTOR_DSX_CONNECT_V2_URL` and API service |
| Connector registers but reads fail | Mounted path and `DSXCONNECTOR_ASSET` do not align | Check `scanVolume.mountPath` and `env.DSXCONNECTOR_ASSET` |
| Monitoring misses changes | Filesystem events do not propagate through the mount | Enable `DSXCONNECTOR_MONITOR_FORCE_POLLING` |

## Upgrade and removal

Upgrade through the same Helm/GitOps workflow with a reviewed chart and image version. Preserve credentials, identity, and persistent state; validate a small scan after upgrade. Uninstalling does not cancel queued scans or delete core history.

### Tear Down

```bash
helm uninstall filesystem -n dsx-connect
```
