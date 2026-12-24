# Connector and filter changes — December 4, 2026

## Code and documentation

- Extract shared repository and control-plane authenticators; retain native SDK credential refresh. GCS composition injects its storage, inventory, and Pub/Sub clients.
- Add shared Graph inventory, tenant SharePoint site/library discovery, explicit-site bootstrap, signed cursors, and qualified file locations. SharePoint inventory defaults to document-library roots grouped by site. OneDrive remains a configured-user-drive adapter.
- Introduce ordered, first-match rsync-style deployment discovery rules and connector-defined matching paths for SharePoint, OneDrive, S3, GCS, Azure Blob, Filesystem, and Jira. Permissions govern access; discovery rules select visible inventory.
- Add profile-owned protection rules to scan enumeration and submission, including matching monitoring events. Quarantine folders are excluded before user rules. Document assignment behavior, path requirements, and provider limitations. Profile-owned monitoring enablement remains pending.
- Improve console navigation, identifier display/copy, page-size selection, bounded discovery continuation, and disconnected-network handling.
- Bump SharePoint, OneDrive, and Salesforce source/chart versions to 2.0.0. A version bump alone does not publish an image or establish connector feature parity.
- Include discovery cadence migration/coverage work and Console Guide documentation already present in the working tree.

## Lab deployment status

SharePoint Helm release revision 2 uses `dsxconnect/sharepoint-connector:0.3.51-tenant-auth-20261203` with library-root inventory and persistent cursor/checkpoint storage. Its protected scope remains intact. AWS, GCS, and Azure use the previously deployed shared-auth pilot images; see the [pilot handoff](2026-12-03-shared-auth-pilot.md). Later GCS composition changes and discovery/protection filters remain source-only and need rebuilt/deployed components plus provider validation.

On December 4, only the console network fix was applied to the existing HTML ConfigMap, followed by a successful API rollout. The served HTML was compared with the exact patched template. This targeted deployment did not publish pending protection-profile UI/backend features.

Asset requests now have a five-second timeout, filter edits immediately abort stale requests before debounce, and disconnected-network errors explain that the visible rows are previously loaded results. The existing bounded page-fill operation also constrains each batch by its remaining time budget. Automated JavaScript checks exercise fetch/body timeouts, cancellation, and successful cleanup.

Local Docker development workloads are stopped. No credential values are included in the deployment notes or Helm values. Repository checks and metadata discovery do not establish complete file-read or monitoring coverage; validate approved test scopes before broad adoption.

## Pre-commit validation

- Control-plane suite: 465 passed, 35 skipped (including optional integration checks).
- Shared auth/discovery/protection/Graph and connector mapping checks: 107 passed.
- GCS connector suite, in its own process: 41 passed. Connector HTTP tests use a module-global app, so mixing multiple connector applications in one test process can produce route-isolation failures; the GCS endpoint check passes when run with its own service suite.
- SharePoint, OneDrive, and Salesforce Helm charts pass lint. MkDocs builds successfully with existing documentation warnings. JavaScript syntax and the focused timeout/cancellation tests pass.
- Changed-file credential/private-key checks reported no matches. Local credential files remain outside the repository.

## API availability follow-up

The API pod later became unready after health-probe timeouts, leaving the service with no ready endpoint and causing ingress 503 responses. Kubernetes restarted the process and restored availability. Inspection identified blocking connector HTTP calls inside async discovery/full-scan routes. Those calls now run in the FastAPI worker thread pool, including connector preview fallback; async job submission remains on its normal event loop.

Regression tests hold each of the three connector operations open while verifying that the health endpoint responds before the operation completes. UI and scheduling checks pass with the change (55 passed, 1 optional integration test skipped).

The lab fix uses the exact running `ui.py` route module with only these I/O changes, stored as the `ui.py` key in ConfigMap `dsx-connect-discovery-cadence-20261130`. The API deployment mounts it at `/app/dsx_connect_v2/dsx_connect_v2/api/routes/ui.py` through its existing `discovery-cadence-source` volume. This intentionally does not deploy the newer profile-filter backend. Remove/reconcile that route-module hotfix mount when moving to a complete rebuilt image containing the source changes, so it does not override newer routes.

No real full scan was launched to validate the fix. The API/service rollout and read-only health/discovery requests verify availability; the stalled-I/O behavior is covered by isolated tests.

## Scan preparation follow-up

After API responsiveness was restored, the SharePoint start request still spent more than twelve minutes enumerating metadata without creating a job. The browser's “Starting scan…” indicator had no progress or cancellation. The individual-scope console flow now uses a 202 preparation handle, page/file progress, an explicit preparation cancellation endpoint, and a persisted start-request/job correlation. It does not automatically retry interrupted starts. The existing full-scan job submission and scheduled/bulk entry points remain compatible.

The lab overlay includes the narrowly patched running route module, updated console functions, and the new `api/scan_preparations.py` module in the same ConfigMap. The rollout interrupted the old metadata-only request; a read-only check before rollout found no SharePoint jobs. No replacement real scan was submitted by the agent. Source profile-filter changes remain outside this targeted deployment.

The full control-plane suite passes (471 passed, 35 optional tests skipped). Browser testing used an in-memory synthetic scope to verify advancing progress and cancellation without creating a real scan job. Preparation is process-local and currently requires a single API process/replica; moving it to durable coordinated worker execution remains future work. On a full rebuilt-image upgrade, reconcile/remove both Python hotfix mounts to avoid overriding newer application code.

## TODO: large-file scanning through `/scan/by_path`

- Current behavior: scan workers should skip oversized files with an explicit size-limit reason, without attempting a binary upload or blocking normal scan work. Determine the effective limit from the configured worker/DSXA limits (the worker default is 2 GiB).
- Future behavior: route oversized files into a dedicated queue for consumption by a large-file worker using `/scan/by_path`. Track this as pending/deferred work rather than silently dropping it or treating it as scanned. Define queue contracts, deduplication, retry/backoff, and terminal outcomes. Treat this as a path staging/transport task rather than increasing `/scan/binary` upload limits.
- Distinguish the binary transport limit from DSXA's configured scan policy and supported file sizes. Determine which files can use path scanning; path transport must not imply bypassing an engine or policy limit. Report explicit skipped/unsupported outcomes when appropriate.
- Stage connector content to storage accessible to DSXA, submit the scanner-visible path, and handle transfer progress, bounded disk usage, cancellation, retries, and cleanup after success or failure.
- Validate with large SharePoint files, including movies, and verify that scan load leaves DSXA health requests responsive.

Incident context: DSXA stopped responding during streamed uploads and logged incomplete chunked request bodies. It recovered after scan consumers were paused and DSXA restarted. Large files are a suspected trigger; a specific file has not been confirmed. Lab scan consumers are currently scaled to zero; their per-pod batch concurrency was reduced from six to one during diagnosis. Restore an appropriate replica count only after reviewing upload handling. The API was not restarted for this incident.

## Monitoring toggle and compact pagination

The protected-assets Monitoring column now provides an accessible On/Off switch for enabled protected scopes. It patches only scope mode (`monitor` or `full_scan`), preserves policy/protection/schedules, and restores the displayed state on save failure. Connector-side monitoring must also be enabled; the switch does not claim runtime delivery health. Scope-owned controls remain transitional until profile-owned monitoring is implemented. Compact pagination and this toggle are included in the targeted lab HTML update after a read-only check found no active scan preparation. Scan consumers remain paused independently.

Focused JavaScript tests cover enabling/disabling, all displayed rows sharing a scope, failed-save rollback, and request timeouts.

## Resource boundaries after VM recovery

Applied lab requests/limits: DSXA 1 CPU/2Gi requested, 4 CPU/8Gi limited; scan worker 250m/256Mi requested, 1 CPU/1Gi limited. DSXA rolled out healthy; scan replicas remain zero. The lab values retain one upload per scan pod. Worker Helm templates now render per-role resources, with scan defaults in the chart. A repeatable strategic merge patch records the separate DSXA limits. The Deployment guide covers resource budgeting, concurrency, size policy, and disk capacity before enabling scans.

Existing size-hint and acquired-length rejection is retained. Source adds a local-file stat check so absent/understated reader lengths do not bypass the size guard. This code improvement is not in the running image yet and needs a rebuilt worker deployment. Unknown-length remote streams still need a bounded-stream safeguard. Validation: 68 worker tests passed; Helm lint/render and MkDocs build passed (existing docs warnings).

## Conservative scan resume

Resumed one lab scan replica on the existing 2.0.44 image with the applied CPU/memory limits. Set both prefetch and batch concurrency to one: batch concurrency alone did not prevent overlapping requests in the live worker. SharePoint work completed and DSXA health remained responsive during the initial check. Core 2.0.45 is published, but its lab rollout remains separate.

## Monitoring capability enforcement

The control-plane service now rejects unsupported monitoring enablement on scope creation, mode changes, and re-enabling. The integration capability is required; registered instances must advertise monitor/events support. Disabling monitoring and unrelated scope edits remain possible. The console receives `monitoring_supported`, disables unsupported Off switches with an explanation, and skips unsupported bulk enable targets. Capability does not establish provider notification/subscription readiness.

The targeted lab overlay adds `control_plane_service.py` to ConfigMap `dsx-connect-discovery-cadence-20261130`, mounted read-only at `/app/dsx_connect_v2/dsx_connect_v2/control_plane/service.py`. Reconcile/remove this additional override along with the route/preparation/HTML overrides when upgrading to a complete image. No monitoring assignments were changed during deployment. Focused service, route, and console checks: 94 passed.

## December 7 product icon refresh

Generated DSX-Connect branding from the approved slanted-tail arrow SVG: transparent/color variants, dark rounded app tile, 16–1024 PNGs, web ICO, Apple touch/PWA icons, and desktop ICO/ICNS. The reproducible generator is `scripts/build_dsx_connect_icons.py` (requires librsvg). Updated docs/header assets, console branding paths/manifest, and legacy UI/desktop packaging assets. Existing desktop installations require a rebuilt package. Provider and DSX-Transfer icons are unchanged.

The lab console receives the static assets through ConfigMap `dsx-connect-brand-arrows-20261207`, volume `product-brand-assets`, mounted at the UI assets `icons` directory and `manifest.webmanifest` subPath. A preflight found no active scan preparation. Reconcile/remove this branding overlay along with the existing source overrides when deploying a complete rebuilt image containing the assets.
