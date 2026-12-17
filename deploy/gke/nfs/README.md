# Private NFS test filesystem

This lab uses real NFSv4.1, served by the `dsx-nfs-lab` Debian 12 e2-micro VM
in `se-project-388112`, zone `us-east4-a`. It has no external IP or service account.
Private address `10.150.0.42` is reserved. Outbound package installation uses the
existing `gs-router` / `gs-test` Cloud NAT.

A retained 10Gi standard persistent disk `dsx-nfs-lab-data` is mounted at
`/srv/nfs` and exported as `10.150.0.42:/`. NFS is TCP-only on 2049, with
root squashing. Firewall rules `dsx-nfs-lab-allow` (800) and
`dsx-nfs-lab-deny` (900), plus export restrictions, allow only GKE's node
`10.150.0.0/20` and pod `10.125.0.0/17` ranges. The Windows VM is not allowed.

The `dsx-nfs-weekdays` instance policy starts at 7 AM and stops at 8 PM
America/Chicago on weekdays, remaining off weekends. The required Compute Engine
service agent already has the scheduler role. The filesystem connector follows
the existing namespace nightly schedule. Both the NFS data disk and connector
state PVC remain intact when stopped. No extra scheduler IAM grants were made.

[startup.sh](startup.sh) installs the NFS server, formats only a blank data disk,
mounts the existing filesystem on later boots, and creates `staging` / `documents`.
It retains existing files. The filesystem root also contains ext4's `lost+found`.
[volume.yaml](volume.yaml) defines the static Retain PV and RWX claim. The
[connector values](../filesystem-bench-values.yaml) mount the share at
`/app/scan_folder`, with a separate 1Gi state PVC. One worker requests
100m CPU / 256Mi memory and is limited to 1 CPU / 1Gi memory.

```sh
kubectl --context gke_se-project-388112_us-east4_gs-cluster apply -f deploy/gke/nfs/volume.yaml
helm upgrade --install filesystem connectors/filesystem/deploy/helm \
  --kube-context gke_se-project-388112_us-east4_gs-cluster \
  -n dsx-connect-bench -f deploy/gke/filesystem-bench-values.yaml --wait --timeout 5m
```

For an independent NFS client write test, create a job from
[write-sample-job.yaml](write-sample-job.yaml). It writes a harmless text file as
UID/GID 1000 and expires after completion. To write files interactively as the same
user through the connector's mount:

```sh
kubectl --context gke_se-project-388112_us-east4_gs-cluster \
  -n dsx-connect-bench exec -it deployment/filesystem-filesystem-connector -- sh
# Files under /app/scan_folder are on the NFS server.
```

Deployment does not protect folders or start scans. The console connector is
**Filesystem NFS lab (GKE)**; protect `/app/scan_folder/staging` to test just the
staging directory. Native filesystem notifications may not cross NFS clients;
forced polling is preconfigured for when monitoring is subsequently enabled.

Validated December 17, 2026: Helm revision 1 deployed, NFSv4.1 mount confirmed,
independent client write readable by connector, folder discovery succeeded,
13 filesystem chart/discovery/remediation tests and Helm lint passed.

## PDF quarantine test — December 17, 2026

The existing Default-protected root was narrowed through the validated control-plane
API to `/app/scan_folder/staging` and assigned **PDF quarantine — asset root**.
Scope ID is `scope_37d273655690447fb417936816b8129a`; monitoring remains off.
The shared profile itself was not changed. The test PDF
`nfs-quarantine-20261217-150450.pdf` was scanned in manual job
`job_3913cb617627424bb6d92c9005fd5add`. DSXA returned Benign, policy reason was
`blocked_file_type:pdf`, and movetag remediation succeeded at
`staging/di-quarantine/nfs-quarantine-20261217-150450.pdf_39101a0ffd`.
The tag sidecar records `dsxa_verdict: Benign` and that policy reason. Source
absence and identical SHA256 after moving were verified. The two harmless text
files remain in staging.

The core API now supports narrowing an existing filesystem scope to a literal
child root, with overlap checks; widening, sibling paths, traversal and wildcards
are rejected. Core image `lab-20261217-scope-narrow1`, Helm revision 25;
39 control-plane tests passed (4 PostgreSQL tests require a configured test DB).
No direct database edits were performed.

Filesystem image `lab-20261217-nfs2` adds scoped, paginated object listing with
connector-side profile selection and quarantine exclusions, replacing the legacy
unscoped preview for scan enumeration. Listing stays inside the configured mount,
rejects outside roots, and skips symlinks. Fourteen filesystem tests passed.
