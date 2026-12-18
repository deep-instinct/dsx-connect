# GKE benchmark lab

Project: `se-project-388112`; Autopilot cluster: `gs-cluster`, region `us-east4`.
Namespace: `dsx-connect-bench`. Existing `dsx-connect` and `deepinstinct` namespaces are unchanged.

## December 11, 2026 upgrade

Built the current working-tree runtime code into private project images:

- `gcr.io/se-project-388112/dsx-connect:lab-20261211`
  digest `sha256:06c7c0ae50e5e7f2db5ee44cbca4ab6efd12a85176f8ac16c53a8a03802f688a`
- `gcr.io/se-project-388112/gcs-connector:lab-20261211`
  digest `sha256:edaea9245c73112f9cac1dcd86596883876dce2e3097642015e51269838b8b62`

Core settings were translated from `DSX_CONNECT_NG` to `DSX_CONNECT_V2`;
connector registration/platform settings were translated to their current names.
The existing GCS instance ID and Workload Identity service account were retained.
GCS monitoring remains disabled. SharePoint is not installed in this namespace.

One scan worker runs with concurrency/prefetch 1, replacing four benchmark workers.
Management, scheduler, and DIANNA workers are enabled. DSXA image
`dsxconnect/dpa-rocky9:4.2.0.2176` remains unchanged.

| Component | CPU request | Memory request | CPU limit | Memory limit |
|---|---:|---:|---:|---:|
| API, PostgreSQL, scan worker, GCS connector (each) | 100m | 256Mi | 1 | 1Gi |
| RabbitMQ | 250m | 256Mi | 1 | 1Gi |
| Other seven workers (each) | 50m | 128Mi | 500m | 512Mi |
| Existing DSXA | 500m | 2Gi | unchanged/unset | unchanged/unset |
| **Total requests** | **1.5** | **4.125Gi** | | |

Previous requests: 6.5 CPUs and 26Gi. These are lab starting allocations,
validated at idle/startup, not throughput sizing under sustained load.

## Persistent state

- PostgreSQL: 8Gi `standard-rwo`, PGDATA in `/var/lib/postgresql/data/pgdata`.
- RabbitMQ: 8Gi `standard-rwo`, stable hostname `dsx-connect-rabbitmq`.
- GCS connector: 1Gi `standard-rwo`, `/app/data`, fsGroup 1000.

Single-writer deployments use `Recreate` to avoid simultaneous writers and RWO
multi-attach failures. RabbitMQ readiness checks the AMQP port.
PostgreSQL and RabbitMQ were backed up while application workloads were paused;
the database and broker definitions were restored before workers resumed.
All queues were empty. Restored database: one integration, zero scopes/jobs/items.
GCS monitoring was disabled; new connector state is now persisted.

Database records, a durable broker message, and a connector state marker survived
controlled pod replacements. The temporary message/queue and marker were removed.
Local backups/configuration are in `/tmp/dsx-gke-backup-20261211` and
`/tmp/dsx-gke-*-values.json`; retain securely until no longer required.
Backups are separate from persistent volumes; PVCs alone do not provide backups.

Do not blindly roll back to the old Helm revision: it used `emptyDir` and old
setting names. Preserve PVC mounts and restore a compatible database backup for
any application downgrade.

## Console access

```sh
kubectl --context gke_se-project-388112_us-east4_gs-cluster \
  -n dsx-connect-bench port-forward service/dsx-connect-api 18091:8091
```

Open <http://127.0.0.1:18091/>. No public console endpoint was created.

## Subsequent upgrades

The checked-in values omit database/broker credential URLs. Preserve the existing
release credentials when applying them; do not reset to chart default credentials.
The private image tags identify this working-tree snapshot, not a published release.

```sh
helm upgrade dsx-connect dsx_connect_v2/deploy/helm \
  --kube-context gke_se-project-388112_us-east4_gs-cluster \
  -n dsx-connect-bench --reuse-values \
  -f deploy/gke/dsx-connect-bench-values.yaml --wait --timeout 5m
helm upgrade gcs connectors/google_cloud_storage/deploy/helm \
  --kube-context gke_se-project-388112_us-east4_gs-cluster \
  -n dsx-connect-bench --reuse-values \
  -f deploy/gke/gcs-bench-values.yaml --wait --timeout 5m
```

Validation: API health, profile catalog, integration list and DSXA status returned
HTTP 200. A generated harmless PDF returned `Benign` / `PDFFileType` through the
scan worker's SDK loader. A plain-text probe returned `Not Scanned` with reason
`File Type Not Supported`. These direct scanner checks do not establish GCS
end-to-end scan throughput or monitoring behavior.
Helm lint passed for both charts; four Helm storage/resource tests and 30 filter/UI
checks passed. No SharePoint monitoring test was performed in GKE.

## SharePoint connector

Active Helm release `sharepoint`, deployment/service `sharepoint-connector`.
Image: `gcr.io/se-project-388112/sharepoint-connector:lab-20261211`;
digest `sha256:4337bb040a364d6c0d7dc9d4fd48478127553fa0bb7d60e5ac304a35c6d1ff74`.
Values: `deploy/gke/sharepoint-bench-values.yaml`; PVC manifest:
`deploy/gke/sharepoint-data-pvc.yaml` (1Gi).

One process/replica, Recreate strategy, 100m CPU / 256Mi RAM requested,
1 CPU / 1Gi RAM limits. Combined bench requests: 1.6 CPUs / 4.375Gi RAM.
Instance ID `sharepoint-gke-bench-1`; integration
`int_9b85518673ed44e0ade7cdbf64591229`.

Credentials are held in Kubernetes Secret `sharepoint-credentials` and the
owner-only local file `~/.dsx-connect-local/sharepoint-gke-bench/.env.local`.
The earlier `sharepoint-debug` file has an expired secret and a different tenant;
it is not used. Microsoft token acquisition and access to the intended Global SE
site both returned HTTP 200 with the current credentials. No values are committed.

Enabled monitor scope: `scope_e00f512259f74e8f8da88b9a4f9de2b3`,
**Global SE / Documents**. Profile **SharePoint dsx-connect — direct files only**
(`gke-sharepoint-monitor-test`) now uses the documented implicit include:

```text
dsx-connect/*
```

See the [filter reference](../../docs/reference/filters.md#select-direct-files-only).
This replaces the equivalent explicit include/exclude rules originally deployed.

All actions are detect-only; no automatic DIANNA. Connector remediation defaults
to `nothing`. Subdirectories and the remainder of the library are excluded.
No baseline scan was triggered. Read-only selection preview returned all eight
matching direct files in five pages, no warning, with `filter_execution=connector`.

Monitor checkpoints start at latest; existing content is not replayed. To test,
upload or modify a small benign supported document directly under `dsx-connect`,
then verify a `connector_monitor` job. A file changed in a child folder should not
queue a job. SharePoint may block EICAR content before DSXA can read it.
The on-premises deployment and its monitor scope remain unchanged.

```sh
helm upgrade sharepoint connectors/sharepoint/deploy/helm \
  --kube-context gke_se-project-388112_us-east4_gs-cluster \
  -n dsx-connect-bench -f deploy/gke/sharepoint-bench-values.yaml \
  --wait --timeout 5m
```

Initial checkpoint verified populated on the persistent disk; no monitor errors
were logged after initialization. Connector readiness passed. The monitor is
ready for a new harmless change; matching/excluded live-change tests remain.

## Profile visibility fix — December 11, 2026

Updated core image to `gcr.io/se-project-388112/dsx-connect:lab-20261211-profiles1`
(digest `sha256:0872279e1b9edf9d6cafff77fe57194cc2fa6f444fbf6601e0ef15bf41f57988`).
Profiles returned by the server through asset assignments are imported into the
browser catalog when absent, so profiles assigned through the API appear in the
table and editor. Existing local edits are retained, IDs are deduplicated, and
server-provided definitions are cloned before browser editing. The server summary
now preserves profile display names from scope/integration configuration.
The browser catalog still stores unassigned drafts locally; this change does not
introduce a shared server-side catalog for unassigned profiles.
Validation: 51 UI route/loading tests, JavaScript syntax, Helm lint, diff checks.

## Implicit include deployment — December 11, 2026

Current core, SharePoint, and GCS images use tag `lab-20261211-implicit1` in the
same private repositories. Digests:

- Core: `sha256:93e40ac867cdfd7f6a13555ccbf772516384d05634f15f3cfc6f5505f10ea556`
- SharePoint: `sha256:1b373a60edeb9d96d00cccad4a271304d654edc006e80ecd2788b11074986f0f`
- GCS: `sha256:2687ebd93c12838e21a36d7a91a5376067ed1f8a77002d4ddec6ff0482674ae9`

The shared parser accepts bare patterns as implicit selections, supplies required
ancestor traversal, and excludes unmatched files. `dsx-connect/*` prunes child
directories; `dsx-connect/**` is recursive. Explicit rsync syntax is unchanged.
The negotiated grammar/cursor binding is `rsync-filter-v2`; older connectors use
core compatibility filtering. All nine core roles and both connectors use the
matching shared code. Persistent state and resource allocations were retained.

Validation: 169 filter, Graph, framework, UI, preview and submission tests passed,
including a simulated monitor delta with direct, nested, outside and quarantine
files. Strict docs build, JS syntax and diff checks passed. Live validation
accepted exactly `dsx-connect/*`; live Test returned ten direct files through
connector filtering, no warning (`has_more=true`). The saved monitor scope uses
the same bare value and preserves detect-only actions. No new live upload was
created by this deployment; the next user upload tests a fresh monitored event
under this syntax. The prior two uploaded documents completed Benign before it.

## Asset-relative quarantine deployment — December 11, 2026

Current core, SharePoint, and GCS tags: `lab-20261211-quarantine1`.
Digests:

- Core: `sha256:e0e7dff8989d37b22f2eea5bbd173c1b576fce415e248cefa0798b0af51c5e06`
- SharePoint: `sha256:fce8af9fff550a94402107fb2eac6aac83dfec42f0b4454bbcb2637ecb2016b3`
- GCS: `sha256:da2e6dc9a5fb788299a114a54fed0e62d5e8ce6d8df2a09e9260034c4fe64024`

Core snapshots protected asset root/platform in remediation envelopes and resolves
relative quarantine destinations before connector execution. Shared profiles do
not share a single destination across assets. Source-relative hierarchy is added
once if requested. The source identity must belong to the protected asset; target
paths cannot escape its root. Older queued scoped requests recover root context
from the control plane. Scoped quarantine errors cannot return successful stub
results. The filesystem adapter additionally rejects resolved symlink escapes;
that adapter was tested locally and is not installed in this GKE namespace.

Automatic selection exclusions now target the asset-root-relative quarantine
folder and descendants, not every nested folder sharing its name. Negotiation
and enumeration cursor binding use `rsync-filter-v3`. Existing bare filter
`dsx-connect/*`, monitor checkpoint, detect-only assignments, storage and resource
limits are retained.

Validation includes the 284-test broader suite, focused root/escape tests,
real harmless filesystem moves for two assets sharing a profile, envelope
roundtrips, preview/submission/monitor filtering and strict docs/JS checks.
No SharePoint files were moved or modified during deployment.

`sharepoint-pdf-quarantine-test-profile.json` is a prepared, **unassigned** test
profile: PDFs are policy violations with quarantine to `di-quarantine`, while
malicious and not-scanned outcomes remain detect-only. Apply only after tenant
move support and approved test-site write permissions are available. The current
app token has only `Sites.Read.All` and `Files.Read.All`; tenant mode still
advertises remediation unavailable. The active monitor remains detect-only.
The PDF test avoids relying on EICAR downloads that SharePoint itself may block.

Future central repositories, metadata/restore manifests and in-place permission
isolation are tracked in [Quarantine TODOs](../../docs/dsx-connect-2/operations/quarantine-todos.md).

Live post-rollout checks passed for the deployed root resolver/envelope,
asset-relative automatic exclusions, API rejection of an escaping destination,
retention of the active detect-only `dsx-connect/*` monitor, and the persisted
SharePoint delta checkpoint. These were non-mutating tenant checks, not a live
SharePoint move test. The prepared PDF profile remains unassigned.

## Live GCS PDF quarantine validation — December 12, 2026

Used existing GCS integration `int_1320915f00c54c9bad9b806bf2e507d0` and bucket
`lg-test-01`. The connector originally had read access only. Added a conditional
`roles/storage.objectAdmin` binding for
`dsx-gcs-connector@se-project-388112.iam.gserviceaccount.com`, restricted to object
names beginning `projects/_/buckets/lg-test-01/objects/dsx-quarantine-test-20261212/`.
Condition title: `dsx-quarantine-test-prefix`. No write access outside that test
prefix was granted by this change.

Two enabled full-scan assets share profile ID `gcs-pdf-quarantine-test`:

- `gcs-quarantine-test-support`: `lg-test-01/dsx-quarantine-test-20261212/support`
- `gcs-quarantine-test-services`: `lg-test-01/dsx-quarantine-test-20261212/services`

Both select `staging/*`. PDF files are policy violations with quarantine to
`di-quarantine`; malicious and not-scanned actions remain detect-only. Uploaded
one generated harmless 607-byte PDF under each asset's `staging/probe.pdf`.

- Support job `job_f3c556380bfc4eeb826c9254f4889d50`: completed, DSXA Benign,
  quarantine succeeded. Destination:
  `gs://lg-test-01/dsx-quarantine-test-20261212/support/di-quarantine/probe.pdf_8a9faea3db`.
- Services job `job_06f587681d5a4350bd0e1cf5f9e4374e`: completed, DSXA Benign,
  quarantine succeeded. Destination:
  `gs://lg-test-01/dsx-quarantine-test-20261212/services/di-quarantine/probe.pdf_df8544fd88`.

Object listing confirmed both quarantined objects and neither staging source.
To isolate automatic exclusions from the staging filter, ran read-only Test with
empty selection, then temporarily applied empty selection and ran a full scan
for each test asset. Both previews and follow-up scans selected zero files.
Original `staging/*` policies were restored in `finally` blocks. Test scopes,
quarantined samples and the prefix-limited write grant remain for continued use.
GCS Pub/Sub monitoring remains disabled; this verifies explicit scans/remediation,
not event-triggered GCS monitoring. SharePoint was not changed.

Follow-up: the current default movetag metadata labels policy-violation
quarantines `Verdict=Malicious` even when the preserved DSXA result is Benign.
Track correction separately; the policy trigger and actual scan verdict are
preserved in job records.

## Quarantine verdict metadata correction — December 12, 2026

Core image `gcr.io/se-project-388112/dsx-connect:lab-20261212-tags2`, digest
`sha256:a21edaa09faaf0fc8e129d75e36d9ccfdbbba5b0b413c2d818ad3b74096c8d73`.
Core emits `dsxa_verdict` from the actual DSXA result, and `policy_reason` from
the policy trigger when present. This applies to requested repository tagging;
provider capability checks remain in force. File-type quarantine no longer
invents a Malicious verdict. Policy reasons now survive the policy-to-remediation
handoff. Regression coverage: 109 checks passed.

The two earlier harmless test objects' custom metadata was corrected: removed
`Verdict`, added `dsxa_verdict=Benign` and `policy_reason=blocked_file_type:pdf`.
Historical job records remain unchanged. A fresh harmless `staging/tag-check.pdf`
was uploaded to the isolated support test asset for live validation.

Fresh live test `job_a8c22f8509b54a228e3304d7ad7f8afc` completed successfully:
Benign PDF, policy violation, quarantine to
`support/di-quarantine/tag-check.pdf_de003ffdda`. Both emitted request tags and
actual GCS metadata matched `dsxa_verdict=Benign` and
`policy_reason=blocked_file_type:pdf`; no legacy `Verdict` tag remained. Verified
metadata on both corrected earlier test objects and removal of the fresh source.

## Protect a subpath UI — December 12, 2026

Core tag: `lab-20261212-subpath2`. New protection-dropdown action opens a dialog
with literal folder/prefix, optional asset name, profile, supported mode, and
previews of the root, relative filter path and quarantine destination. Saving
performs a bounded metadata listing, rejects overlaps, and creates only protection.
No scan is started. Empty object-store prefixes are allowed. API:
`POST /api/v1/ui/assets/protected-subpath`. Unsupported providers/modes,
wildcards, traversal and unavailable connectors do not create scopes.

After saving, the console selects the connector and Protected coverage and filters
to the new root, because bucket discovery does not enumerate arbitrary prefixes.
Errors name conflicting existing assets and never replace parent protection.

Validation: 67 subpath/API/UI-route tests initially passed; subsequent focused
browser-logic tests passed; final 18 subpath tests include configured-row visibility.
JavaScript syntax, strict docs build and diff checks passed. Browser end-to-end
created these empty test roots in `lg-test-01` using **GCS PDF quarantine test**:

- **GCS UI prefix test**: `dsx-quarantine-test-20261212/ui-prefix` (initial dialog test).
- **GCS prefix UI demo**: `dsx-quarantine-test-20261212/ui-created` (final creation/navigation test).

The final browser showed the new asset protected, `staging/*` selection, monitoring
unavailable/disabled, and last scan `never`. For the next manual PDF quarantine
test, upload a harmless PDF under `ui-created/staging/`, then Start Full Scan.
Quarantine resolves to `ui-created/di-quarantine`. Both roots are inside the
existing test-only write grant; no new provider permissions were added.

During initial browser verification, PostgreSQL was briefly rescheduled and asset
refreshes returned connection errors. The persistent database recovered and both
existing configuration and the newly created scope remained intact. The relay
worker recovered after its database-dependent restart. No database data reset
or scope replacement was performed.

### Selection-aware asset actions and dialog theme (2026-12-12)

Deployed core image `lab-20261212-actions2` at Helm revision 19
(digest `sha256:4081bc88a82f83f151ad4f4782953519d73892cdc445f96f916e562fa1da365e`).
The Actions menu reports eligible selection counts and checks protection state,
active scans, and connector capabilities. Protect supports reviewed bulk assignment;
Protect a subpath requires one compatible asset. The server rechecks capabilities
and preserves existing protection. Reviews show skipped assets and reasons.

The subpath dialog now uses the console dark surface, light text, cyan focus
outline, and dark native controls. Live browser verification confirmed unavailable
scan/monitoring actions for an unprotected GCS bucket, available protection actions,
and the themed dialog. The user's unsaved `lg-test-01/staging` draft was restored;
no protection was applied or scan started during this verification.

Validation: 83 broader tests passed, then 15 final focused tests passed including
capability changes after review. JavaScript syntax, strict docs build, and diff
checks passed. All core and connector deployments were available after rollout.

### Separate protection assignment from activation (2026-12-12)

Deployed `lab-20261212-protection-setup` (digest
`sha256:1f2f558e82ceee7b03fdbf6ccffa80d99c7da460b4a5b64fd73c476cc9609bf3`).
Removed the subpath dialog's protection mode selector. Assigning a profile creates
protection with monitoring off; manual scans, schedules, and monitoring are separate
subsequent actions. Updated the concept documentation and dialog explanation.
Validation: 20 relevant tests, JavaScript syntax, and diff checks passed. The live
GKE console showed the simplified dialog; the unsaved staging draft was restored
without creating protection or starting work.

### Staging-root PDF quarantine test (2026-12-12)

Protected `lg-test-01/staging` as `scope_83a52691971040cbaa8b180cd286067b`
using **GCS PDF quarantine — asset root**, a copy of the PDF test profile with
empty file selection (all eligible files). Existing staging-filtered assignments
were preserved. Monitoring remains off. With explicit user approval, added
`roles/storage.objectAdmin` for the GCS connector service account conditional on
`projects/_/buckets/lg-test-01/objects/staging/` (condition title
`dsx-staging-quarantine-test`). This grant remains for further testing.

Uploaded one harmless 607-byte PDF. Job `job_23c54695cdff4e82a7cf7616252dc047`
completed: DSXA Benign, policy reason `blocked_file_type:pdf`, quarantine succeeded.
Listing confirmed the source moved to
`gs://lg-test-01/staging/di-quarantine/quarantine-probe-20261212.pdf_32af74b0f4`.
Metadata preserved `dsxa_verdict=Benign` and the policy reason.
Follow-up job `job_fb3a1416de81417fa6ba422dc66125ea` selected zero objects, confirming the quarantine folder was excluded.

## Azure Blob connector — December 14, 2026

Installed Helm release `azure` into `dsx-connect-bench` using
[azure-bench-values.yaml](azure-bench-values.yaml). Image:
`gcr.io/se-project-388112/azure-blob-connector:lab-20261214-azure1`, digest
`sha256:c482795f483dd820447798dd8c6246f2830bc5024e0a319b3fdcefdd7b21dd47`.
One worker/replica; 100m CPU and 256Mi memory requests, limits 1 CPU/1Gi;
1Gi persistent connector state, Recreate strategy, fsGroup 1000. The Azure Helm
chart now supports optional persistence and resource settings.

Credential source: existing local `azbench-connector/.env.local`, projected via
Kubernetes Secret `azure-storage-credentials`. Older debug/compose credentials
failed authentication and were not used. No credential values are stored here.
The connector requires a default container for readiness: `lg-test-01`.
Display name **Azure Blob Storage (GKE)**, integration
`int_1305977a41d543c5922ca943fa43a865`. Control-plane registration and live discovery
succeeded for five containers: dsx-connect-files, lg-test-01, lg-test-02, rh-test-01,
scale-test. All remained unprotected; no scan, schedule, monitoring, or remediation
was enabled. Four Azure connector tests and Helm lint/render checks passed.

### Azure staging PDF quarantine validation — December 14, 2026

Added provider-paged, prefix-scoped Azure object listing, with connector-side
selection and quarantine exclusion. The listing endpoint only accepts the
configured container and roots within any configured prefix. Deployed Azure image
`lab-20261214-azure2` (Helm revision 3), digest
`sha256:14b76734f9d3e655ec3c2762f81b2139b8fd88c1006d7fcbc56672ecfea273e8`.
Five connector tests passed, including provider prefix/cursor use, root-relative
selection, quarantine exclusion, and rejection of other containers.

Created **Azure lg-test-01 / staging**, scope
`scope_ccbea56c99ed450fa7c30b00843bd31a`, using existing
**GCS PDF quarantine — asset root** profile (provider-independent policy; empty
selection, PDF quarantine, root-relative di-quarantine). Monitoring remains off.
Uploaded one harmless 607-byte PDF to the previously empty staging prefix.
Job `job_08c5ee27a55344fd9c2a3d3062b1fbe0` scanned it as Benign and quarantined it
for `blocked_file_type:pdf`. Direct Azure listing confirmed the source was moved
to `lg-test-01/staging/di-quarantine/quarantine-probe-20261214.pdf_ac2ff1d49b`,
with `dsxa_verdict=Benign` and `policy_reason=blocked_file_type:pdf` metadata.
No Azure IAM changes were needed; the existing account credential allowed writes.
Follow-up scan `job_29d31bfd70644da9ba20de4f7de8d95f` selected zero files, confirming quarantine exclusion.

### Demo fixes: overlap messages and Azure containers — December 14, 2026

Core `lab-20261214-overlap1` (Helm revision 21) adds the conflicting protected
asset name, selector, and next steps to overlap errors; the console displays
the message instead of raw JSON. Live validation named Azure lg-test-01 / staging
and explained profile reassignment versus removing conflicting protection.

Azure `lab-20261214-azure4` allows enumeration of other containers in the same
configured account (while retaining configured-prefix restrictions). Enumeration
returns explicit `azblob://container/key` reader references; read and remediation
handlers use that container rather than the default readiness container. This
fixes preparation for the newly protected lg-test-02. Core/service and connector
checks passed (36 tests), followed by 7 connector tests including an explicit
selected-container read with an encoded special-character filename.
Live bounded lg-test-02 scan `job_5a975341b9b841158cf8a5836f8738f5` completed
preparation and scanning without read errors. The selected existing archive received
DSXA Not Scanned (not a connector preparation/read failure). No profile changes
were made to the user's lg-test-02 protection. Azure monitoring remains paused.

## Nightly lab pause — December 14, 2026

Installed native Kubernetes CronJobs for all three application namespaces:
8 PM pause / 7 AM resume Monday–Friday, America/Chicago; paused over weekends.
Volumes, databases, queue state, and configuration are retained. See
[nightly operations](nightly/README.md) for behavior, validation, and overrides.

### SharePoint remediation preparation — December 15, 2026

A fresh Graph token includes Sites.Selected alongside the existing read roles.
Uploading harmless `dsx-connect/remediation-probe-20261215.pdf` into Global SE /
Documents succeeded (HTTP 201), verifying site write access. No permissions were
changed by this check. Tenant-mode same-drive move support is prepared behind
`sp_remediation_enabled` (default false); validates item tenant/drive/site, source
root, destination containment, local file/folder types and collision behavior.
Ten Graph tests passed. Deployment and live quarantine verification remain pending
renewed GCloud login. The active protection profile was not changed.

### SharePoint quarantine verified — December 15, 2026

Deployed SharePoint `lab-20261215-remediation2`, Helm revision 8, digest
`sha256:bc311d0889cb0f1489b09be96fa8e8be375d2c26437fda91ec39eddf79bf4599`.
`DSXCONNECTOR_SP_REMEDIATION_ENABLED=true` enables validated same-drive moves in
tenant inventory mode. Existing Sites.Selected write permission was used; no
Entra/site permission was changed. Integration capabilities explicitly allow move
and deny delete/tag/movetag. SharePoint native tagging is not implemented.

For a bounded test, temporarily applied PDF quarantine selection limited to
`dsx-connect/remediation-probe-20261215.pdf` and an explicit move-only plan.
The generic non-compliance policy otherwise requests movetag, which is rejected
by the accurate capability declaration. Initial identity handling was corrected
to accept both spitem IDs and canonical SharePoint paths; ten Graph tests passed,
including same-drive checks, root containment, destination collision handling and
canonical file identities. Full library traversal was cancelled in favor of a
single known-item scan to avoid enumerating unrelated documents.

Final job `job_41d41776541f479391516d07a8e8e5a7` completed: DSXA Benign, PDF
policy violation, quarantine succeeded. Graph verified the same item ID moved to
`Global SE / Documents / di-quarantine/remediation-probe-20261215.pdf_d72ed58482`
and the original dsx-connect source returned 404. This is relative to the protected
library root, not the source folder. Original profile
`gke-sharepoint-monitor-test` (dsx-connect/*, detect-only) was restored with monitoring
still enabled. No other SharePoint file was selected for remediation.

The overnight pause and morning resume Jobs were also observed completed.

### Automatic SharePoint PDF quarantine — December 15, 2026

At user request, left **SharePoint PDF quarantine — move only** active on
Global SE / Documents (`scope_e00f512259f74e8f8da88b9a4f9de2b3`) with monitoring
enabled and `dsx-connect/*` file selection. PDFs trigger same-drive quarantine to
the library-root di-quarantine folder, using the explicit move-only plan.

Uploaded harmless `dsx-connect/automatic-quarantine-probe-20261215.pdf` (607 bytes).
No manual scan was started. Monitoring created
`job_9d8b73939db744a29aa472406c7b1278` with source `connector_monitor`; scan, policy
and remediation completed successfully. DSXA Benign; policy reason
`blocked_file_type:pdf`; applied action move. Direct Graph verification confirmed
the same item ID under di-quarantine and the original source path returned 404.
The quarantine profile remains active for subsequent dsx-connect direct-file uploads.

## Azure Event Grid queue consumer — December 15, 2026 (subscription blocked)

Verified storage ARM resource:
`/subscriptions/74f35018-52da-4cae-abfa-473ed0a5b14d/resourceGroups/DeepInstinct-vnet-eus/providers/Microsoft.Storage/storageAccounts/dsxconnectsa`.
Created queues dsx-connect-blob-events and dsx-connect-blob-events-poison using the
existing credential. Deployed healthy consumer image `lab-20261215-eventgrid2`,
digest `sha256:a0ba9adc5d9e27520da78db8b1b8001301ce6fe00f34dd7eb1fc88b78f0dd7fc`.
Queue settings are in azure-bench-values.yaml; credentials remain in the existing
Secret. SQLite dedup state resides on the persistent connector volume. Eleven
connector tests passed plus image SDK/config imports; live startup was healthy.

Native monitoring is NOT enabled on the staging protected asset yet. Azure denied
Event Grid subscription creation because logang@deepinstinct.com lacks
Microsoft.EventGrid/eventSubscriptions/write on this storage account. No event
subscription was created and no automatic scan test was claimed. An admin can run
[create-staging-subscription.sh](../azure/create-staging-subscription.sh) from the
repository root or grant EventGrid EventSubscription Contributor at the account
scope (destination write access is also required). Then verify provisioning,
enable integration monitoring and staging scope mode, upload a new harmless PDF,
and confirm connector_monitor job + quarantine location. See
[Event Grid monitoring](../azure/README.md) for message handling and retention.

## DSXA private Windows VM endpoint — December 16, 2026

Created `dsxa-private` internal LoadBalancer service at `http://10.150.0.9:5000`,
restricted to win2022-agent-test's private IP 10.128.0.17/32. Cross-region VPC
access is enabled (Windows us-central1-a -> GKE us-east4). Reserved address and
service are persistent; no public forwarding endpoint was created. GCP network
test passed 50/50 probes and scanner API returned Benign for a harmless PDF.
See [private endpoint details](dsxa-private-endpoint.md) and
[service manifest](dsxa-private-service.yaml). Windows upload helper:
`scripts/windows/scan-dsxa-private.ps1`. The overnight schedule still stops DSXA.

## Private console and IP-restricted public endpoints — December 16, 2026

At user request, added public DSX-Connect console/API
`http://136.23.74.73:8091` and public DSXA `http://35.199.53.28:5000`, allowed only
from 35.146.207.39/32. Reserved regional PREMIUM addresses dsx-console-public and
dsxa-public. Generated allow/deny firewall rules were inspected. Added private
console access at `http://10.150.0.9:8091` for the Windows VM 10.128.0.17/32,
sharing the existing private scanner VIP on a different port. Existing ClusterIP
services remain intact. See [endpoint operations](public-endpoints.md).

The bench namespace was resumed early using saved replica counts, databases/queue
first; no data reset was performed. The other two application namespaces were not
resumed by this one-off job. The weekday/nightly schedule remains active.
Public DSXA scanned a harmless PDF as Benign from the approved public source IP.
Public console HTTP 200 / Operator Console content verified from the approved
source, and public console configuration analysis reported REACHABLE. Windows
VM private console connectivity passed 50/50 probes. Public scanner live PDF scan
returned Benign.

## HTTPS with nip.io and Let's Encrypt — December 16, 2026

Public console: https://console.136.23.74.73.nip.io
Public DSXA: https://dsxa.35.199.53.28.nip.io

Reused both public VIPs, replacing raw public 8091/5000 with 80/443 through Caddy.
HTTPS is allowed only from 35.146.207.39/32 at explicit firewall and proxy layers.
Port 80 serves only active ACME validation; ordinary requests return 404. Trusted
production certificates and renewal account data live on two persistent 1Gi PVCs.
TLS proxies follow the existing bench nightly schedule. Private Windows endpoints
remain as documented. See [TLS operations](tls/README.md). Console 200 and scanner
Benign response verified over trusted HTTPS; non-allowlisted HTTPS was denied.

### Console hostname renamed — December 16, 2026

The active console hostname is now `https://dsx-connect.136.23.74.73.nip.io`.
It replaces the console-prefixed hostname. The public IP, HTTPS source allowlist,
DSXA hostname and nightly schedule are unchanged.

## Partial protection visibility — December 16, 2026

Deployed core image `gcr.io/se-project-388112/dsx-connect:lab-20261216-partial1`
(digest `sha256:6e7ad791cfc6ca57dba09bd5bf0ecc63cbcfe3b0006dfdc5c6aaa73928221bf2`),
Helm release `dsx-connect` revision 22 in `dsx-connect-bench`.

Parents with enabled protected subpaths show Partially protected and child profile
names. Parent profile assignment is unavailable in the row and bulk Actions menu;
the API overlap check remains authoritative. View protected subpaths opens a
searchable, paginated list with profile, status and View asset navigation. Disabled
child protections are also listed and continue to prevent overlapping assignment.
Coverage is calculated from stored scopes without additional provider enumeration.

Validation: 67 API/action tests passed, followed by 5 focused tests including the
new selector rendering check; JavaScript syntax and strict docs build passed.
Live HTTPS verification confirmed `lg-test-01` is partial with five children,
whole-parent Protect disabled, subpath search and child navigation working.
No protection assignments were changed and no scans were started.

### Shared PDF profile name and green partial indicator

Renamed the existing shared `gcs-pdf-quarantine-staging-root` profile to
**PDF quarantine — asset root** on both GCS and Azure staging assignments;
only display names changed. Cached console profile names refresh from server
assignment summaries. Partial protection now uses the green `--good` color,
retaining its distinct half-filled icon.

Deployed `lab-20261216-partial3`, digest
`sha256:ee8242f3e3fdd49706126d14a3937ecdae283c07a1ee6e2ec5cd4f30b7aae470`.
JavaScript syntax and three console action tests passed. Live Azure parent and
subpath views show the new name; computed partial icon color is `#4ee08d`.

## AWS S3 connector — December 17, 2026

Release `aws` in `dsx-connect-bench` uses [AWS bench values](aws-bench-values.yaml),
image `gcr.io/se-project-388112/aws-s3-connector:lab-20261217-gke2` (digest
`sha256:fed3144ebc5817efba6c89bac6f542a0b5ad36c413a7735561073ba53864579d`).
The stable instance is `aws-gke-bench-1`, account boundary `511569469187`.
Existing local AWS connector credentials are projected from the Kubernetes Secret
`aws-storage-credentials`; no credentials are stored in values files.

The connector has a 1Gi persistent volume, one worker, 100m CPU / 256Mi memory
requests and 1 CPU / 1Gi memory limits. The namespace's existing nightly schedule
includes this deployment automatically and retains its volume. Monitoring is off;
deployment alone does not assign protection or start scans. Account-wide readiness
checks bucket listing when no fixed bucket is configured. All twelve S3 tests
and Helm lint passed. Live discovery returned 75 buckets, inventory refresh was
queued, and the console reports AWS S3 (GKE) healthy with zero protected scopes.

```sh
helm upgrade aws connectors/aws_s3/deploy/helm \
  --kube-context gke_se-project-388112_us-east4_gs-cluster \
  -n dsx-connect-bench --reuse-values \
  -f deploy/gke/aws-bench-values.yaml --wait --timeout 5m
```

## Filesystem connector and private NFS lab — December 17, 2026

Deployed `filesystem` release revision 1 in `dsx-connect-bench`, connector
**Filesystem NFS lab (GKE)** / `filesystem-nfs-gke-bench-1`, integration
`int_35c9ecf6fda54e1ebc444be9ca4a3ede`. Image
`gcr.io/se-project-388112/filesystem-connector:lab-20261217-nfs1`, digest
`sha256:62b8f0eec58912eb2ced785183d2eb6bea380f2e35d7c9c45eb73578a6d55b87`.

The connector mounts a real private NFSv4.1 filesystem from a small scheduled VM,
with persistent data and state. Independent client write/read and folder discovery
passed; no protection or scans were enabled. See [NFS lab operations](nfs/README.md)
for network restrictions, weekday schedule, storage and sample-file access.

### NFS staging PDF quarantine verification

NFS staging now uses **PDF quarantine — asset root**. A benign PDF was moved into
its own `staging/di-quarantine` with verdict/reason sidecar; source absence and
unchanged contents verified. See [test details](nfs/README.md#pdf-quarantine-test--december-17-2026).
Core `lab-20261217-scope-narrow1` (digest
`sha256:28cd4fbf1387e4cb6bcc27e9dcff94a0ea9ef5bbc75ede911b76e29773f5e8aa`)
adds validated filesystem scope narrowing. Filesystem `lab-20261217-nfs2` (digest
`sha256:a26e771b303f5dd9f175e986fab87a498cd96bccaab728a515dfee05bd4fabc3`)
adds scoped listing and protected-root quarantine exclusion. Existing shared
profile definitions remain unchanged; monitoring is off.

## Single scan-worker throughput check — December 17, 2026

Compared the original 1/1/1 scan configuration with 16/16/8 (prefetch/window/
concurrency) using the same 512 GCS objects, 167.46MiB, proxy reads and scan-only
batch recovery. Clean baseline runs reached 5.03 and 5.94 files/s; tuned runs
reached 22.46 and 20.93 files/s, all 512 files completed with zero failures in
those runs. Transition runs were excluded because the previous pod still consumed
while terminating; use pod-deletion barriers when comparing configurations.

The original worker arguments were restored after the experiment; no chart
release or general defaults were changed. An opt-in measured preset is
[scan-only-throughput-values.yaml](scan-only-throughput-values.yaml). See
[results and limits](../../docs/dsx-connect-2/operations/gke-scan-only-tuning-2026-12-17.md).
The relay already enables PostgreSQL notifications automatically; a live
`LISTEN dsx_ng_outbox` session was verified. Five seconds is its fallback sweep
interval, not a fixed delay for every job. Listener reconnection remains a
hardening item.

## Namespaces — demo and perf (December 18, 2026)

`dsx-connect-bench` was renamed to **`dsx-connect-demo`** (namespace rename =
recreate; Postgres started fresh, connectors re-registered). Public IPs
136.23.74.73 / 35.199.53.28 and private 10.150.0.9 were re-bound to the demo
namespace services; console and DSXA HTTPS URLs are unchanged.

**`dsx-connect-demo`** — the demo/dev environment. Internet-exposed via the
Caddy TLS proxies (`deploy/gke/tls/proxies.yaml`) and `public-services.yaml` /
`*-private-service.yaml`. Helm releases: `dsx-connect`, `aws`, `azure`,
`filesystem`, `gcs`, `sharepoint` using the existing `*-bench-values.yaml`
files. Owns its own `dsxa-scanner` deployment (not helm-managed; recreated
from live spec) and the `dsx-nfs-lab` PV/PVC pair.

**`dsx-connect-perf`** — internal-only performance/benchmark namespace. Same
six helm releases with fresh PVCs; no LoadBalancer services and no TLS
proxies (the public/private IPs are pinned to demo). Access via
`kubectl port-forward svc/dsx-connect-api 8091:8091`. Workers use
`deploy/gke/dsx-connect-perf-values.yaml`, which points
`DSX_CONNECT_V2_SCANNER__BASE_URL` at the shared DSXA in `dsx-connect-demo`
(`dsxa-scanner.dsx-connect-demo.svc.cluster.local:5000`). Connectors reuse the
`*-bench-values.yaml` files unchanged.

Perf caveats:

- Same backing resources as demo: the Azure connector consumes the same Event
  Grid queues (competing consumers split events), filesystem sees the same
  NFS export, GCS/AWS/SharePoint point at the same tenants. Use dedicated
  test data (bucket prefixes, NFS subdirs, or file-gateway uploads) for
  clean benchmarks.
- Shared DSXA means scanner saturation is a shared resource; deploy a second
  `dsxa-scanner` in perf if scanner isolation is needed.
- GCS Workload Identity: `dsx-gcs-connector` GSA trusts
  `serviceAccount:se-project-388112.svc.id.goog[dsx-connect-perf/gcs-connector]`
  (and `dsx-connect-demo/gcs-connector`).
- NFS PVs are per-namespace (`dsx-nfs-lab`, `dsx-nfs-lab-demo`,
  `dsx-nfs-lab-perf`) all pointing at the same 10.150.0.42 export.
