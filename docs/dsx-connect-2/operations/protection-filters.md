# Protection profile filters

Protection profiles own file-selection rules. In the profile editor, use **Protection Filter → Include / exclude rules**. Applying the profile to an asset stores those rules with its protection configuration. No per-asset filter override or separate reusable “area” assignment is introduced.

Core release `2.0.45` includes this implementation. Deploy its matching API, console, and workers together; older lab source overlays can hide newer controls or backend behavior. Existing connector images can deliver their normal file metadata; connectors that cannot provide a relative filename/path cannot support nonempty protection rules.

## Rule semantics

Rules use the same ordered rsync-style subset as [Discovery filters](../deployment/connectors/discovery-filters.md#configure-ordered-rules). The first matching user rule wins, and unmatched paths are included. Paths are relative to the protected asset, rather than the connector's discovery root. Empty rules select all files except quarantine.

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

The runtime considers quarantine targets configured for malicious, non-compliant, not-scanned, and explicit verdict remediation plans. If none is present, the conventional `di-quarantine` directory is excluded. Matching uses literal directory components, including configured nested paths, rather than substring or wildcard matching. Thus `hold/file.pdf` is excluded when `hold` is quarantine, but `hold-report.pdf` is not. Matching directory sequences are excluded anywhere along the known repository/file path, including when the protected scope is inside quarantine.

This special quarantine exclusion is applied ahead of the ordinary ordered user rules; user exclusions otherwise retain first-match semantics. Historical quarantine folders are not tracked automatically after changing the destination: retain an explicit rule for a former folder if it should remain excluded.

## Enumeration and monitoring

- Manual and scheduled scope scans apply the profile selection during enumeration, before the requested scan limit. Excluded entries do not consume the eligible-file limit. Preview counts reflect matching files in the fetched page and remain approximate if more provider pages exist.
- The scan submission service applies the same rules before publishing file work. This also covers incoming connector monitoring batches when their assets can be matched to protected scopes. A mixed batch evaluates each matching asset's own profile.
- A batch with no eligible files completes successfully with zero scan items. `filterExcludedCount` records entries excluded at submission. Entries already removed during enumeration are not counted again there. No file read or scan request is published for excluded items.
- Filtered full scans require connector object listing. They do not silently fall back to a selector-only or preview scan that cannot enforce file selection.
- Incoming events must identify a matching protected asset and supply a usable file path to use its profile. Unscoped submissions use integration defaults; opaque handles alone do not establish scope or filename. Resolve connector attribution before relying on profile filtering for that source.

Raw connector object-listing endpoints still report repository data; profile selection is enforced by scope-scan enumeration and submission. This is not a provider-side traversal optimization. Monitoring capability, deployment infrastructure, and the current protected-scope monitoring mode remain separate; adding these rules does not itself enable monitoring. Moving monitoring enablement into the profile remains separate work.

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
