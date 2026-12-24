# Connector and Asset Model

In DSX-Connect 2, a connector represents access to a repository platform or other governed boundary. An asset represents a location or content set within that boundary. This distinction lets one connector expose multiple repositories, paths, buckets, shares, or other scopes without turning each one into a separate platform integration.

The Google Cloud Storage connector is a useful example because one connector can discover many buckets while operators choose exactly which buckets or prefixes should be protected.

## GCP connector example

The GCS connector has four separate responsibilities:

1. Authenticate to Google Cloud.
2. Represent a stable GCP platform boundary in DSX-Connect 2.
3. Discover buckets and report them as assets.
4. Read, monitor, and remediate only the assets that DSX-Connect 2 has placed under protection.

Those responsibilities should not be collapsed into one `bucket` setting. The credential determines what Google Cloud APIs the connector can access. The platform key identifies the connector boundary. Protected scopes determine what DSX-Connect 2 is authorized to act on.

## 1. Authenticate the connector

The connector uses Google Application Default Credentials. There are two common ways to provide them:

### Workload Identity Federation

For GKE, the recommended production model is Workload Identity Federation. The Kubernetes service account is annotated to impersonate a Google service account, and the connector receives credentials through the cluster's workload identity integration. No service-account JSON key is mounted in the pod.

For non-GKE Kubernetes environments, generic external Workload Identity Federation can provide an external account credential configuration to the pod.

### Mounted service-account JSON

For local labs or transitional deployments, the chart can mount a Secret containing a Google service-account JSON file. This is simpler to start with, but the key must be protected and rotated as an operational credential.

The authentication choice controls how the connector obtains Google credentials. It does not change the DSX-Connect 2 asset model or the discovery flow.

See [Google Cloud WIF for GCS Connector on GKE](../reference/google-cloud-wif-gke.md) and [GCS Connector Deployment](../dsx-connect-2/deployment/connectors/google-cloud-storage.md) for configuration details.

## 2. Define the platform boundary

The connector registers with DSX-Connect 2 using a platform type and a stable platform key:

```yaml
env:
  DSXCONNECTOR_PLATFORM: "gcs"
  DSXCONNECTOR_PLATFORM_KEY: "projects/example-gcs-project"
  DSXCONNECTOR_INSTANCE_ID: "gcs-prod-project-1"
```

These values have different meanings:

| Setting | Meaning |
| --- | --- |
| `DSXCONNECTOR_PLATFORM` | The connector adapter type. For Google Cloud Storage, use `gcs`. |
| `DSXCONNECTOR_PLATFORM_KEY` | A stable operator-chosen label for the platform boundary, such as a project, folder, organization, or account. It does not grant access. |
| `DSXCONNECTOR_INSTANCE_ID` | The identity of this running connector instance. Changing it creates a separate connector record. |

The platform key is useful for grouping and operating the integration. It is not automatically read from the service-account JSON and is not a substitute for IAM.

## 3. Discover bucket assets

For broad discovery, configure `DSXCONNECTOR_GCS_ASSET_INVENTORY_SCOPE` with a Cloud Asset Inventory scope:

```yaml
env:
  DSXCONNECTOR_GCS_ASSET_INVENTORY_SCOPE: "projects/example-gcs-project"
```

The scope can be a project, folder, or organization. The connector uses the Google credentials and the permissions granted at that scope to discover buckets. A connector running in one region can discover buckets in other Google Cloud locations; the Kubernetes cluster region does not limit the inventory scope.

Discovery makes buckets visible to DSX-Connect 2. It does not automatically protect every discovered bucket.

The resulting relationship is:

```text
Google credentials and IAM
    -> Cloud Asset Inventory discovery scope
        -> discovered GCS buckets and prefixes
            -> DSX-Connect 2 assets
```

`DSXCONNECTOR_ASSET` remains available as a configured single-bucket fallback for labs, repository checks, or the `configured_asset` discovery source. For normal v2 operation, protected scopes select the actual scan targets instead of putting one bucket in every connector values file.

## 4. Select protected assets

After registration and discovery, the Operator Console can show the connector and its discovered assets. Newly discovered buckets appear as **Unprotected** until an operator creates a protected scope for them.

The operator can:

1. Open the GCS connector under **Assets > Connectors**.
2. Review discovered buckets using the **All** or **Unprotected** coverage filter.
3. Select one or more discovered buckets, or choose **Protect a subpath…** in a row’s protection dropdown to create a narrower folder/prefix root.
4. Create or assign a protected scope.
5. Choose the protection profile and policy for that scope.
6. Confirm that the assets appear under the **Protected** coverage filter.

The protected scope is the control-plane decision that changes a discovered bucket into an active protection target. It determines where scans, monitoring events, remediation, and governed file operations are allowed to create work.

The same operation can be performed through the control-plane API. The API model associates a protected scope with an integration and an asset selection; jobs then reference the integration and scope rather than relying on a connector-wide bucket default.

![DSX-Connect 2 Operator Console showing the Assets > Connectors list](../assets/screenshots/gcs-connectors-list.png)

*Figure 1: The `google-cloud-storage-connector` appears as the third GCS entry in the connector list. Its row currently reports one protected scope.*

![DSX-Connect 2 Operator Console showing unprotected GCS assets](../assets/screenshots/gcs-assets-unprotected.png)

*Figure 2: The connector-specific asset view shows 14 discovered buckets, with the coverage filter set to `unprotected` and no protection profile assigned yet.*

![DSX-Connect 2 Operator Console showing a protected GCS asset](../assets/screenshots/gcs-assets-protected.png)

*Figure 3: `lg-test-01` is now protected and assigned the default protection profile, while the same connector inventory still shows other buckets as `unprotected`.*

## Asset roots and file-selection filters

A **protected asset root** is an exact repository location: a bucket, bucket/prefix, document library, folder, or filesystem directory. It establishes the starting point for enumeration and the boundary used to associate files with protection. Keep the root stable and free of wildcards. The root does not grant provider permissions; the connector identity still needs access.

A **file-selection filter** chooses eligible files beneath that root. Paths in a Protection Profile are relative to each asset using the profile. Use the [filter reference](../reference/filters.md) for syntax, including documented bare includes such as `staging/*`. A filter changes file selection; it does not create a different asset root.

| Platform | Example protected root | Example path seen by its filter |
| --- | --- | --- |
| GCS / S3 | `my-bucket/team-a` | `staging/report.pdf` |
| Azure Blob | `my-container/team-a` | `staging/report.pdf` |
| Filesystem | `/data/team-a` | `staging/report.pdf` |
| SharePoint / OneDrive | A document library, or a folder within it | `staging/report.pdf` |

Provider adapters use their own canonical selectors. For example, SharePoint scope identities identify the tenant and drive as well as the selected folder; a human-readable site/library label alone is not the API selector.

### When to choose a narrower root

Choose a folder or prefix as the root when it is the stable area being protected: a team's documents, an inbound upload location, or a repository partition. This gives it its own protection assignment, scan history, and root-relative quarantine destination.

Keep a wider root and use filters when the asset is intentionally the whole repository and the selection cuts across it: PDFs in many folders, temporary-file exclusions, or a profile reused over similarly structured libraries.

| Desired selection | Wider root plus filter | Narrower root plus filter |
| --- | --- | --- |
| Everything beneath `team-a` | Root `my-bucket`; filter `team-a/**` | Root `my-bucket/team-a`; empty filter |
| Direct files beneath `team-a` | Root `my-bucket`; filter `team-a/*` | Root `my-bucket/team-a`; filter `*` |
| PDFs throughout a bucket | Root `my-bucket`; filter `*.pdf` | Keep the bucket root when all folders belong to this asset |
| Files dropped directly into one staging area | Root `my-bucket`; filter `team-a/staging/*` | Root `my-bucket/team-a/staging`; filter `*` |

The first two rows can select the same files, but they do **not** establish identical operational boundaries. Changing the root changes relative paths, assignment identity and where a relative quarantine folder resolves. Review those effects before replacing an existing protected scope.

### Enumeration cost

An exact prefix can let object-storage providers narrow their listing requests at the source. A folder root can likewise start traversal at that folder. Filters may prune directories or metadata before files are returned, but an arbitrary include/exclude expression often still requires listing candidate metadata first. Excluding most files does not necessarily avoid most enumeration work.

Prefer the smallest stable root that represents the intended asset, then use simple filters within it. Do not assume a filter is translated into a provider-side query or that every provider implements folder roots identically.

Separate roots can partition large repositories into manageable scans and failure domains. In v2, several protected scopes can share one connector; creating a root does not require deploying another connector. Parallel enumeration still depends on scheduling, adapter capabilities, concurrency and provider limits. Additional connector replicas alone do not partition the repository.

### Shared profiles and quarantine

Suppose `Support Cases / Documents` and `Professional Services / Documents` share a profile with filter `staging/*` and quarantine path `di-quarantine`. Each selects its own direct staging files, and each resolves quarantine under its own **Documents** root. The filter does not move quarantine into `staging`.

Likewise, root `my-bucket/team-a` resolves quarantine to `team-a/di-quarantine`. Making `my-bucket/team-a/staging` the root instead resolves it to `team-a/staging/di-quarantine`. The resolved quarantine directory and its contents are automatically excluded from scanning. Provider remediation capabilities and permissions still apply.

See [Protection Profile selection and quarantine](../dsx-connect-2/operations/protection-filters.md) for implementation and compatibility details.

### Protect a subpath in the console

Under **Assets → Protected**, use **All** or **Unprotected** coverage to find the parent bucket, container, library or folder. In its protection dropdown, choose **Protect a subpath…**. Alternatively, select exactly one compatible asset and use **Actions → Protect a subpath…**.

1. Enter a literal relative folder/prefix, such as `uploads/team-a`. Do not enter wildcards or the bucket name again.
2. Choose a Protection Profile. Creating protection does not start a scan, create a schedule, or enable monitoring. Configure those separately afterward; monitoring requires connector support and event infrastructure.
3. Review the resulting asset root, example filter-relative path, profile selection rules and quarantine destination.
4. Click **Protect subpath**. The connector checks the new location using a bounded metadata request, then the control plane creates the protected asset. No full scan starts automatically. After saving, the table opens the Protected view filtered to the new root, even when that prefix is not a separately discovered asset.

For example, parent `my-bucket` plus subpath `uploads/team-a` creates root `my-bucket/uploads/team-a`. An empty profile filter selects all eligible files beneath it; `*` selects direct files only. A profile's `di-quarantine` resolves beneath that new root.

Object-storage prefixes need not have folder-marker objects or contain files yet. A successful metadata check confirms that the connector can list the selector at creation time; it is not a guarantee of future access or remediation permission. Monitoring still requires the connector's event infrastructure.

Overlapping scopes are rejected, including existing parent/child protection. The dialog identifies the conflicting asset and leaves existing protection unchanged. Disabling a scope does not delete its assignment or remove this overlap constraint. Replacing or splitting parent protection requires a separate explicit decision.

The control-plane API also supports the same operation through `POST /api/v1/ui/assets/protected-subpath`, with `integration_id`, `parent_selector`, `subpath`, `definition`, optional `display_name`, and `mode` (`full_scan` or `monitor`). Paths are validated server-side; unsupported provider/mode combinations and unavailable connectors do not create a scope.

## Discovery is not protection

This distinction is central to the v2 model:

| Layer | Example | What it answers |
| --- | --- | --- |
| Authentication | WIF or service-account JSON | Which Google Cloud APIs can the connector call? |
| Platform boundary | `projects/example-gcs-project` | Which connector/integration does this instance represent? |
| Discovery | Cloud Asset Inventory | Which buckets are visible to the control plane? |
| Asset | `bucket-a` or `bucket-a/incoming/` | Which repository location can be selected? |
| Protected scope | Bucket or prefix plus profile | Which locations should DSX-Connect 2 actively protect? |
| Monitoring | GCS notifications and Pub/Sub | Which changes can enter the protection workflow? |

A bucket may be discoverable but intentionally unprotected. A bucket may also be protected for scanning without monitoring enabled, depending on the desired operating mode and the connector's configured capabilities.

## Monitoring and scanning

For event-driven protection, Google Cloud bucket notifications publish object changes to Pub/Sub and the connector consumes the subscription. Google Cloud determines which buckets emit events; DSX-Connect 2 determines whether an event maps to an enabled protected scope.

In practice:

- configure notifications for buckets that should publish object events;
- configure the connector to consume the Pub/Sub subscription;
- create protected scopes for buckets or prefixes that should be acted on;
- use a full scan to establish baseline coverage;
- keep monitoring enabled to converge on subsequent creates, updates, and overwrites.

The connector may receive an event for a bucket that is not protected. That event should not create scan or remediation work until the control plane confirms that the asset belongs to an enabled protected scope.

## Why the separation matters

The connector supplies access and capabilities. DSX-Connect 2 supplies identity, asset selection, protection scope, policy, job state, and audit context. This lets one GCS connector represent a project, folder, organization, or storage estate without requiring one connector deployment per bucket.

The same model applies to other platforms:

- a filesystem connector can expose folders or mounted roots;
- a collaboration connector can expose sites, drives, or mail stores;
- an object-storage connector can expose buckets and prefixes.

For the broader architecture, see [DSX-Connect 2 Architecture](architecture.md). For the application-facing use case, see [Governed File Movement](governed-file-movement.md).


## Actions for selected assets

The Actions menu shows eligible counts against the total selected. Unavailable
actions are disabled:

- **Protect…** assigns a chosen profile to unprotected or disabled assets after a server-side review. Existing enabled protection is preserved, and scans do not start automatically. Resuming a disabled asset retains its prior monitoring mode.
- **Protect a subpath…** requires exactly one compatible asset with known protection state and an enabled connector supporting reads and enumeration.
- **Scans → Start** requires enabled protection, connector read/enumeration support, and no known active scan. The server rechecks eligibility before submission.
- **Scans → Stop** requires an active scan, including a scan still running after protection was disabled.
- **Monitoring → Enable** requires enabled protection and monitoring support, with monitoring currently off.
- **Monitoring → Disable** requires configured monitoring; it remains available when monitoring support is no longer advertised.

Mixed selections are reviewed with eligible/skipped counts before applying changes.
Read and enumeration capability changes are rechecked when bulk protection or scan
operations execute. Connector event infrastructure remains necessary for monitoring.

### Parents with protected subpaths

A discovered bucket, library, or folder can be **Partially protected** when enabled
protected assets exist below it. The parent row shows the child profile names;
this does not mean every file in the parent is protected. **View protected subpaths**
opens a searchable list of configured child assets, their paths, profiles and
status, with a **View asset** action to manage each one.

Whole-parent profile assignment is unavailable while descendant scopes are
configured, because parent and child protection roots cannot overlap. You can
protect a different non-overlapping subpath, or remove existing child protection
before protecting the whole parent. Disabled child configurations are shown as
disabled rather than counted as active protection, but must also be resolved
before assigning whole-parent protection. Bulk Protect skips these parents.
Coverage comes from stored scope configuration, without enumerating repository
files or making extra provider requests.
