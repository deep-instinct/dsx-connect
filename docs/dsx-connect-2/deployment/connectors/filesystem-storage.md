# Filesystem storage setup

Prepare a readable mounted data source before installing the [Filesystem connector](filesystem.md). Install the corresponding CSI driver before creating a CSI-backed PV/StorageClass. Replace example addresses, share names, filesystem IDs, and credentials; the snippets are platform starting points, not complete CSI-driver installations.

Create the namespace before applying namespaced storage resources:

```bash
kubectl create namespace dsx-connect --dry-run=client -o yaml | kubectl apply -f -
```

## Storage Architecture

In Kubernetes, this filesystem volume is typically provided using a PersistentVolumeClaim (PVC) backed by a StorageClass.

For a deeper dive into Kubernetes storage concepts, see [Reference: Kubernetes Storage](../../../reference/kubernetes-storage.md).

```mermaid
flowchart TD
    SC[StorageClass]
    PV[PersistentVolume]
    PVC[PersistentVolumeClaim]
    POD[Filesystem Connector Pod]
    MOUNT[Mounted volume at /app/scan_folder]
    ASSET[DSXCONNECTOR_ASSET=/app/scan_folder]

    SC --> PV
    PV --> PVC
    PVC --> POD
    POD --> MOUNT
    MOUNT --> ASSET
```

### Kubernetes-managed storage

Most Kubernetes clusters use dynamic provisioning, where a StorageClass automatically creates a PersistentVolume when a PVC is requested.

Common examples include:

| Platform | Typical StorageClass |
| --- | --- |
| k3s / local clusters | NFS, Longhorn |
| AWS | EFS |
| Azure | Azure Files |
| GCP | Filestore |
| On-prem | NFS, CephFS |

### RWX Storage and Multi-Replica Deployments

Some Kubernetes storage backends support ReadWriteMany (RWX), allowing multiple pods to mount the same filesystem volume.

RWX storage does not automatically enable horizontal scaling of the Filesystem connector.
Connector replicas do not coordinate enumeration of the filesystem.
If multiple replicas scan the same root directory, they may enumerate the same files independently.

For large datasets, partition storage across multiple connector assets instead of running multiple replicas against the same directory.

Example sharding pattern:

```text
/data/shard1
/data/shard2
/data/shard3
```

Each connector instance scans a different root directory.

---

## Create storage

Choose the storage model that matches your platform and filesystem access mode.
All examples below use the same claim name, `dsxconnect-scan-pvc`, referenced during connector install as `scanVolume.existingClaim`.

!!! info "Static vs Dynamic provisioning"
    Static provisioning is typically used when the filesystem already exists and contains files to scan.
    Dynamic provisioning is useful when Kubernetes should create and manage storage automatically.

=== "k3s/Colima + NFS"

    Ensure an NFS server/export exists and is reachable from your cluster nodes.

    Example `nfs-storageclass.yaml`:

    ```yaml
    apiVersion: storage.k8s.io/v1
    kind: StorageClass
    metadata:
      name: nfs-csi
    provisioner: nfs.csi.k8s.io
    parameters:
      server: 10.0.0.25
      share: /exports/dsxconnect
    reclaimPolicy: Retain
    volumeBindingMode: Immediate
    mountOptions:
      - nfsvers=4.1
    ```

    Example `scan-pvc.yaml`:

    ```yaml
    apiVersion: v1
    kind: PersistentVolumeClaim
    metadata:
      name: dsxconnect-scan-pvc
      namespace: dsx-connect
    spec:
      accessModes:
        - ReadWriteMany
      storageClassName: nfs-csi
      resources:
        requests:
          storage: 100Gi
    ```

    Apply:

    ```bash
    kubectl apply -f nfs-storageclass.yaml
    kubectl apply -f scan-pvc.yaml
    ```

=== "k3s + Windows Share (SMB/CIFS)"

    Use this when your data lives on a Windows SMB share and you want Kubernetes storage resources to manage mounts.

    Install the SMB CSI driver in the cluster:

    ```text
    https://github.com/kubernetes-csi/csi-driver-smb
    ```

    Example `smb-credentials.yaml`:

    ```yaml
    apiVersion: v1
    kind: Secret
    metadata:
      name: smb-credentials
      namespace: dsx-connect
    type: Opaque
    stringData:
      username: "dsxconnect"
      password: "<share-password>"
    ```

    Example static `scan-pv-pvc.yaml` for scanning existing share-root data:

    ```yaml
    apiVersion: v1
    kind: PersistentVolume
    metadata:
      name: dsxconnect-scan-pv
    spec:
      capacity:
        storage: 100Gi
      accessModes:
        - ReadWriteMany
      persistentVolumeReclaimPolicy: Retain
      storageClassName: ""
      csi:
        driver: smb.csi.k8s.io
        volumeHandle: dsxconnect-scan-root-vol-001
        volumeAttributes:
          source: "//smb.example.com/scan"
        nodeStageSecretRef:
          name: smb-credentials
          namespace: dsx-connect
    ---
    apiVersion: v1
    kind: PersistentVolumeClaim
    metadata:
      name: dsxconnect-scan-pvc
      namespace: dsx-connect
    spec:
      storageClassName: ""
      accessModes:
        - ReadWriteMany
      resources:
        requests:
          storage: 100Gi
      volumeName: dsxconnect-scan-pv
    ```

    Apply:

    ```bash
    kubectl apply -f smb-credentials.yaml
    kubectl apply -f scan-pv-pvc.yaml
    ```

    !!! warning "SMB change detection"
        SMB/CIFS mounts often do not emit inotify events in containers.
        If monitor mode is enabled, force polling for reliable detection.

=== "k3s/Colima + Local Filesystem"

    For single-node development clusters, you can bind to local node storage.

    !!! note "k3s on Colima vs Linux host"
        For k3s in Colima, start Colima with a host mount so `hostPath` paths are visible to the k3s node VM:

        ```bash
        colima start --kubernetes --mount /Users/<you>/dsx-data:w
        ```

        For k3s on a Linux host, `hostPath` uses native host paths.

    Example `scan-pv-pvc.yaml`:

    ```yaml
    apiVersion: v1
    kind: PersistentVolume
    metadata:
      name: dsxconnect-scan-pv
    spec:
      capacity:
        storage: 100Gi
      accessModes:
        - ReadWriteMany
      storageClassName: ""
      hostPath:
        path: /var/dsx-connect-2-test
    ---
    apiVersion: v1
    kind: PersistentVolumeClaim
    metadata:
      name: dsxconnect-scan-pvc
      namespace: dsx-connect
    spec:
      storageClassName: ""
      accessModes:
        - ReadWriteMany
      resources:
        requests:
          storage: 100Gi
      volumeName: dsxconnect-scan-pv
    ```

    Apply:

    ```bash
    kubectl apply -f scan-pv-pvc.yaml
    ```

    !!! warning "hostPath limitations"
        `hostPath` ties the workload to a node and is not recommended for multi-node production clusters.

=== "AWS EKS (EFS CSI)"

    Use this when running on EKS with the AWS EFS CSI driver.

    Example `efs-storageclass.yaml`:

    ```yaml
    apiVersion: storage.k8s.io/v1
    kind: StorageClass
    metadata:
      name: efs-sc
    provisioner: efs.csi.aws.com
    parameters:
      provisioningMode: efs-ap
      fileSystemId: fs-12345678
      directoryPerms: "750"
    reclaimPolicy: Retain
    volumeBindingMode: Immediate
    ```

    Example `scan-pvc.yaml`:

    ```yaml
    apiVersion: v1
    kind: PersistentVolumeClaim
    metadata:
      name: dsxconnect-scan-pvc
      namespace: dsx-connect
    spec:
      accessModes:
        - ReadWriteMany
      storageClassName: efs-sc
      resources:
        requests:
          storage: 100Gi
    ```

    Apply:

    ```bash
    kubectl apply -f efs-storageclass.yaml
    kubectl apply -f scan-pvc.yaml
    ```


Return to [Filesystem deployment](filesystem.md#deployment).
