# Protection profile filters

Protection profiles own file-selection rules. In the profile editor, use **File selection → Include / exclude rules**. Applying the profile to an asset stores those rules with its protection configuration. No per-asset filter override or separate reusable “area” assignment is introduced.

Core release `2.0.45` includes this implementation. Deploy its matching API, console, and workers together; older lab source overlays can hide newer controls or backend behavior. Existing connector images can deliver their normal file metadata; connectors that cannot provide a relative filename/path cannot support nonempty protection rules.

## Rule semantics

Use the [filter reference](../../reference/filters.md) as the source for syntax and examples. Its `DSXCONNECTOR_FILTER` shorthand examples, such as `sub1/*`, remain valid for that connector setting. Protection Profiles accept those bare include selections too; explicit rule lists remain available when more control is needed.

Use bare `dsx-connect/*` to select only direct files, or `dsx-connect/**` for recursive selection. Bare patterns imply include, automatically allow required parent traversal, and exclude unmatched files. Multiple bare patterns form a union.

Explicit rules follow [rsync's inline sender-selection semantics](../../reference/filters.md): first matching rule wins and unmatched paths are included unless a bare selection adds the implicit final exclusion. Excluded directories prune all descendants. Rule lines and copied `--include`, `--exclude`, `--filter`, and `-f` arguments remain supported. Paths are relative to the protected asset. Empty rules select all otherwise eligible files.

For example, scan PDFs at any depth:

```text
+ */
+ *.pdf
- *
```

Include directories so traversal to their matching files remains possible. To exclude a subtree while otherwise selecting everything:

```text
- /archive/***
```

These rules select scan input; they do not classify file types or change access permissions. The profile's separate File Types settings govern post-scan compliance behavior.

## Quarantine is always excluded

The profile's quarantine folder and its contents are automatically excluded **before user rules**. A broad inclusion such as `+ /***` cannot bring them back into scanning. The profile editor shows this exclusion separately from the editable rule text.

The runtime considers quarantine targets configured for malicious, non-compliant, not-scanned, and explicit verdict remediation plans. Each target is relative to the protected asset root, independently of the file-selection pattern. If none is present, the conventional `di-quarantine` directory is excluded. Matching uses the exact scope-relative directory and descendants, including configured nested paths, rather than substring or wildcard matching. Thus `hold/file.pdf` is excluded when `hold` is quarantine, but `hold-report.pdf` and `other/hold/file.pdf` are not. Repository paths and unrelated folders with the same name do not override the protected asset root.

This special quarantine exclusion is applied ahead of the ordinary ordered user rules; user exclusions otherwise retain first-match semantics. Historical quarantine folders are not tracked automatically after changing the destination: retain an explicit rule for a former folder if it should remain excluded.

## Enumeration and monitoring

- Manual and scheduled scope scans apply the profile selection during enumeration, before the requested scan limit. Excluded entries do not consume the eligible-file limit. Preview counts reflect matching files in the fetched page and remain approximate if more provider pages exist.
- The scan submission service applies the same rules before publishing file work. This also covers incoming connector monitoring batches when their assets can be matched to protected scopes. A mixed batch evaluates each matching asset's own profile.
- A batch with no eligible files completes successfully with zero scan items. `filterExcludedCount` records entries excluded at submission. Entries already removed during enumeration are not counted again there. No file read or scan request is published for excluded items.
- Filtered full scans require connector object listing. They do not silently fall back to a selector-only or preview scan that cannot enforce file selection.
- Incoming events must identify a matching protected asset and supply a usable file path to use its profile. Unscoped submissions use integration defaults; opaque handles alone do not establish scope or filename. Resolve connector attribution before relying on profile filtering for that source.

### Connector filtering contract

SharePoint is the first connector to support request-level protection filtering. Core negotiates `enumeration_filter` capability across every live connector instance before using `POST /objects/query`. The body contains `scope`, `limit`, `cursor`, and `protection_policy` (resolved selection fields, including quarantine targets). Responses explicitly report `selection_applied`. Filtered-request failures never fall back to unfiltered enumeration. Older connector versions continue to use GET object listing with control-plane filtering; scan jobs record `filterExecution` as `connector` or `control_plane`.

The profile's `protection_filter` overrides the integration policy default when non-null. An explicit empty string selects all otherwise eligible files; omitted/null inherits the default. Neither overrides deployment restrictions. SharePoint's optional `DSXCONNECTOR_PROTECTION_RESTRICTION` is a separate rsync rule set, evaluated relative to each protected scope and intersected with the effective protection filter. It defaults to empty. Existing `DSXCONNECTOR_FILTER` remains an independent legacy restriction with its existing semantics; it is not reinterpreted as rsync rules. This new restriction setting is currently implemented by SharePoint; other providers must implement it before using it.

Registration and heartbeats expose `labels.selection` with the `rsync-filter-v3` rule format, deployment restriction, legacy filter and configured root. The Connectors table's **Protection filtering** details show these settings read-only. Older versions show **not reported**, rather than implying no restrictions.

SharePoint applies the shared matcher before returning file metadata and before enqueueing monitored changes. Scope-relative excluded directories, including quarantine, are pruned before fetching their children. File patterns may still require provider metadata listing; Graph filtering is not assumed to support arbitrary rsync rules. Limits count matching files, each request has a bounded provider-call budget, and an empty page can still have a continuation cursor. Cursors are bound to scope, effective selection, deployment restriction, and the legacy filter; changed rules require restarting enumeration.

Monitoring reads current protection rules each cycle while preserving the drive delta checkpoint. Changing rules affects subsequent observed changes; newly included historical files require an explicit baseline scan. Existing queued work is unchanged. Deploy matching shared code, connector, API, and console before relying on the feature. The December 8 lab images are `dsxconnect/dsx-connect:2.0.45-profile-filters-20261208` and `dsxconnect/sharepoint-connector:2.0.0-profile-filters-20261208`. Both images are published and deployed to the lab. All nine core roles and the SharePoint connector rolled out ready. These are explicit lab tags, not a general connector release.

The coordinated rollout updates all core roles to the same core image and the SharePoint connector to its matching image. Remove the older `discovery-cadence-source` code/HTML mounts and the SharePoint `graph-continuation-fix` mount when switching to these images: the images contain those fixes and leaving the mounts would hide newer code. Preserve the branding-assets overlay, connector identity, protected scopes, checkpoint PVC, and existing resource/concurrency limits. Set the advertised SharePoint version to match the deployed image.

Live validation confirmed capability/restriction reporting, filtered enumeration of the existing `dsx-monitor-test-20261208.txt` under `Global SE / Documents / dsx-connect`, continuation across ten pages, rejection of a cursor reused with changed rules, and the console matching the release image. A post-rollout scan of the existing harmless text file completed with a Benign verdict, DSXA remained reachable, and the connector retained its persisted delta checkpoint without reported monitoring errors. No library protection rules were changed. Fresh include/exclude monitoring events under a modified profile still require a separate controlled test; startup health is not evidence of that test.

For validation, first perform read-only filtered enumeration against a small known folder using `POST /objects/query`; verify matching paths, empty-page continuation, changed-filter cursor rejection, and deployment-restriction metadata. Then use a detect-only profile and compare baseline and monitored-file selection. Profile changes affect every asset to which that changed configuration is reapplied; do not narrow an existing library's monitoring merely to test a folder.

Other connectors retain their current listing behavior until they implement and advertise the contract. Monitoring capability, deployment infrastructure, and the current protected-scope monitoring mode remain separate; adding these rules does not itself enable monitoring. Moving monitoring enablement into the profile remains separate work.

## Relative paths by provider

| Provider | Protection matching path |
| --- | --- |
| SharePoint / OneDrive | Drive-relative path beneath the protected folder/library. Canonical Graph identities supply the path; opaque item download handles do not. |
| AWS S3 / GCS | Object key beneath the protected bucket/prefix. The bucket and selected prefix are removed before matching. |
| Azure Blob | Blob path beneath the protected container/prefix. Cloud monitoring attribution includes the configured asset when events carry only a relative key. |
| Filesystem | File path beneath the protected directory. The actual absolute event path takes precedence over an unrelated basename. |
| Jira | `ISSUE-KEY/attachment-filename`, obtained from enumeration metadata or a monitor's issue/filename identity or attribution. Attachment IDs alone are insufficient. |

Use a small approved test scope to validate a profile before adopting it broadly. Invalid rule syntax is rejected when saving a profile or assigning its policy through the API. A filter that cannot obtain a reliable matching path produces an error instead of assuming that a file matches.

## Changes and assignment

The current console catalog stores profile definitions and copies them when applied to assets. Reapply an edited profile to update already assigned assets; editing the catalog alone does not rewrite every existing scope. This retains the current protection assignment model.

Saving rules does not start a scan, enable monitoring, revoke provider access, cancel already queued work, or change discovery visibility. Existing queued work is not re-filtered. Legacy connector `DSXCONNECTOR_FILTER` settings continue to apply independently; profile rules do not broaden a connector's existing enumeration limits. The legacy scope-level `filter_expression` field is not used as a second override.


## Profile editor outcomes

The revised editor groups three remediation outcomes: **Malicious**, **Not scanned**, and **Policy violations**. Policy violations include DSXA non-compliant verdicts and the profile's disallowed file-type and encryption rules. File selection remains separate: rsync exclusions prevent scan work, while violation rules classify observed scan outcomes for remediation. The editor uses a wider responsive layout and keeps Save/Cancel in its footer.

The optional **Encrypted files** rule uses DSXA's explicit `Encrypted file` reason; it does not infer encryption from unrelated scan failures. When enabled, those files use the policy-violation action, including Detect Only, ahead of the generic Not scanned action. Malicious detections keep their own action even when a profile rule also matches. Existing legacy treat-as-malicious configurations without a category action retain their prior behavior.

The wider editor and matching policy engine are deployed together in the lab through targeted console and policy-worker overlays. Renaming the UI category does not change the existing `non_compliant` API keys. Connector remediation capabilities still apply; SharePoint tenant mode does not gain quarantine support from this editor.


## Test draft file-selection rules

In the profile editor's **File selection** section, choose a protected asset and click **Test**. The preview returns up to ten files **selected by the unsaved rules**. There is no separate sample-folder setting: the rules define the selection boundary. For example, to select only the `dsx-connect` folder and all its descendants beneath a library root:

```text
+ /dsx-connect/***
- *
```

For direct files only, use the [complete direct-file example](../../reference/filters.md#select-direct-files-only). `*` does not become recursive; the surrounding rules establish traversal and what happens to unmatched paths.

The first rule includes that directory and its descendants; the second excludes everything else. A positive rule alone does not exclude unmatched paths. Bare `dsx-connect/*` and `dsx-connect/**` are accepted directly as implicit include selections. For SharePoint `Global SE / Documents`, select that library as the test asset; rules match paths such as `dsx-connect/report.pdf`.

Capable connectors receive the draft rules through the same filtered-enumeration contract used for scans. Older connectors use bounded control-plane filtering before filling the ten-file sample. Deployment restrictions and the draft quarantine exclusion still apply. Nothing is saved, downloaded for scanning, or submitted as scan work.

The preview allows up to twelve connector pages within an eight-second listing budget, with each request limited to five seconds. It reports when more matches may remain and preserves collected samples with an incomplete-preview notice if a later page fails. Zero samples within the budget does not prove that the whole asset has zero matches. Editing rules, quarantine settings, target asset, or base profile clears stale results.

`POST /api/v1/ui/policies/test-selection` accepts `scope_id` and the draft policy `definition`. It returns matching relative paths, a sample limit, page count, `has_more`, and filtering execution mode. The removed `subpath` field is rejected so stale clients cannot silently keep using the old independent folder control.


## Rsync compatibility rollout

The parser now uses actual rsync ordering and default inclusion, replacing the unreleased exclusion-first profile implementation. It is deployed in the lab through ConfigMap `dsx-connect-rsync-filters-20261209`, alongside the console/API overlay. Raw rules and copied rsync filter arguments are equivalent. The December 11 GKE update additionally accepts documented bare patterns in Protection Profiles, Test, and monitoring. Before rollout, inspect any assigned nonempty profile filters and rewrite earlier experimental allowlists explicitly; no such assigned filters were found in the lab preflight. Browser-local drafts using bare patterns are accepted by the updated validator.

Core negotiates the `rsync-filter-v3` syntax label before pushing a profile to a connector; older advertised formats use core compatibility filtering. Object-listing cursors include the matcher version so pagination cannot continue under changed semantics. Deploy the shared parser, policy validator, API/console, and SharePoint code together. This change does not modify discovery-filter semantics or legacy connector deployment filters.


## Asset-relative quarantine destinations

A shared profile with quarantine path `di-quarantine` resolves independently for
each protected asset. `Support Cases / Documents` uses its own
`Documents/di-quarantine`; `Professional Services / Documents` uses its own
`Documents/di-quarantine`. A `staging/*` selection does not make the target relative
to `staging`. A protected folder `Documents/team` instead resolves to
`Documents/team/di-quarantine`.

Core snapshots the protected asset root/platform in each remediation message and
passes a resolved repository path to the connector. With path preservation on,
only the source path relative to that protected asset is appended, once. Relative
targets cannot contain parent traversal, absolute paths, or another repository URI.
Scoped quarantine failures are not replaced with a successful stub result.

The destination is excluded before ordinary selection rules in enumeration,
preview, scan submission and monitoring. Profile sharing does not create one
shared destination across assets. Existing unscoped legacy remediation requests
retain their older connector-target behavior.

This path contract does not enable unsupported provider actions. SharePoint tenant
mode remains detect-only until its remediation capability and required provider
permissions are implemented. No live SharePoint moves are implied by path tests.
Future [central quarantine and in-place containment TODOs](quarantine-todos.md)
are tracked separately.
