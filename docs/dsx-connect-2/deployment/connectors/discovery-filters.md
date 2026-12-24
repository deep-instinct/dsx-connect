# Discovery filters

Deployment discovery filters select which accessible resources a connector returns as assets. They do not grant or revoke access. Provider IAM, Graph grants, account permissions, and filesystem permissions determine what the connector can access.

This implementation requires connector images containing the shared discovery matcher and provider path mappings. The earlier lab auth/inventory pilot tags do not establish that support, and a newer core image does not upgrade connector code. [Protection filters](../../operations/protection-filters.md) are a separate core/profile feature; the legacy `DSXCONNECTOR_FILTER` setting retains its existing behavior.

## Configure ordered rules

Set `DSXCONNECTOR_DISCOVERY_FILTER` in the connector's deployment environment. Helm values preserve multiple lines using a YAML block scalar:

```yaml
env:
  DSXCONNECTOR_DISCOVERY_FILTER: |
    # Hide these sites from SharePoint discovery.
    - /sites/HR/***
    - /sites/Legal/***
```

An empty filter returns all assets the adapter normally discovers. Rules use a supported subset of [rsync filter semantics](https://www.samba.org/ftp/rsync/rsync.html):

- One `+ pattern` (include) or `- pattern` (exclude) rule per line. `include pattern` and `exclude pattern` are aliases. Blank lines and lines beginning with `#` are ignored.
- Rules are evaluated in order; **the first matching rule wins**. Unmatched paths are included. Exclusions do not override an earlier matching inclusion.
- `*` and `?` match within one path component. Character classes such as `[0-9]` are supported. A whole-component `**` matches across zero or more components; terminal `/***` matches a directory and its descendants.
- Leading `/` anchors a rule to the connector's virtual discovery root. Patterns containing an internal `/` are also root-relative. Other patterns match a basename at any depth. Trailing `/` matches directories only.
- An excluded parent prevents traversal to its children. Includes beneath it cannot reopen it. Include parent directories when constructing an allowlist.

Matching is case-sensitive and uses forward slashes. Spaces inside names are literal; do not quote individual patterns. This setting is a multiline rule file, not a shell command or comma-separated list. Unsupported rule types/modifiers, merge files, backslash escapes, malformed classes, and embedded globstars such as `pre**post` are rejected. Filters are limited to 256 rules, 2,048 characters per pattern, and 65,536 characters overall. Leading/trailing whitespace on a rule is trimmed; names requiring trailing whitespace are not supported.

### Select only specific SharePoint sites

```yaml
env:
  DSXCONNECTOR_DISCOVERY_FILTER: |
    + /sites/
    + /sites/SupportCases/***
    + /sites/Engineering/***
    - /***
```

The `/sites/` parent inclusion is intentional. Use actual site URL paths, not the friendly site labels in the console. A site displayed as “Support Cases” might have URL path `sites/SupportCases`; confirm the path before writing rules. For a site under `/teams/`, use `/teams/` paths instead. A matching inclusion earlier than an exclusion wins, so place exceptions deliberately.

## What each connector matches

Connectors define their virtual paths. Canonical selectors and credentials remain unchanged. Paths below describe inventory candidates, not a new file enumeration scheme.

| Connector | Discovery matching path | Application and limits |
| --- | --- | --- |
| SharePoint, tenant mode | Site URL path followed by Graph library name: `sites/SupportCases/Documents` or `teams/Engineering/Documents`. A root-site library is simply `Documents`. | Excluded sites are skipped before library listing. Excluded libraries are omitted before optional folder discovery. Library-root granularity remains the default. Optional folder candidates append their drive-relative path. Tenant discovery cursors are bound to the rules and must restart after a rule change. |
| SharePoint, configured mode | Resolved site URL path / resolved Graph library name / drive-relative folder path. | Filters the configured library/folder inventory returned by the legacy configured-drive adapter. Site/drive resolution may occur before filtering. |
| OneDrive | `users/<configured-user-id>/<drive-relative-folder-path>`; the drive root is `users/<configured-user-id>`. | Filters the configured drive root and immediate folder candidates. The user ID is the exact configured Graph user ID or UPN. This does not discover other tenant users. |
| AWS S3 | Bucket name, or `bucket/configured-prefix` for a configured prefix asset. | Filters owned-bucket listing results and configured assets. It does not filter object keys or remove the permissions required for listing buckets. S3-compatible stores use their returned bucket names. |
| Google Cloud Storage | Bucket name, or `bucket/configured-prefix` for a configured prefix asset. | Applies to configured assets, SDK bucket listing, and Cloud Asset Inventory results. Project/folder/organization scope stays in connector configuration; project IDs are not added to the matching path. Object keys are not discovery assets. |
| Azure Blob | Container name, or `container/configured-prefix` for a configured prefix asset. | Filters configured assets and container listing results within the configured storage account. Account names are not added to the path. Blob keys are not discovery assets. |
| Filesystem | Directory path relative to the configured mount root. The root has an empty matching path; immediate child `private` matches `/private/***`. | Filters the configured root and immediate directory candidates. This does not change filesystem walking, file reads, OS access, or monitoring. Symlink/quarantine exclusions already enforced by the adapter remain in effect. |
| Jira | Project/space key, such as `ENG`. The explicit configured-JQL asset uses the literal path `configured-jql`. | Filters project discovery, demo project discovery, and the configured-query inventory row. It does not parse JQL or filter issues/attachments. Demo restrictions continue to apply independently. |
| Salesforce / M365 Mail | No v2 discovery-filter mapping implemented. | No support is implied by a shared base configuration field. These adapters require their own discovery contract and documented matching paths before adoption. |

For non-Graph adapters, provider listing can occur before filtering. Filtering does not guarantee that excluded resource metadata is never requested from the provider; use permissions when access must be prohibited. The shared framework also refuses discovery with configured rules if an adapter has no registered path mapping.

### Other examples

AWS S3 or GCS, show only buckets beginning with `production-`:

```yaml
env:
  DSXCONNECTOR_DISCOVERY_FILTER: |
    + /production-*/***
    - /***
```

Azure Blob, hide an archive container:

```yaml
env:
  DSXCONNECTOR_DISCOVERY_FILTER: |
    - /archive/***
```

OneDrive, hide one immediate folder on the configured drive:

```yaml
env:
  DSXCONNECTOR_DISCOVERY_FILTER: |
    - /users/alex@example.com/Personal/***
```

Jira, show only the ENG and SUPPORT projects:

```yaml
env:
  DSXCONNECTOR_DISCOVERY_FILTER: |
    + /ENG/
    + /SUPPORT/
    - /***
```

## Discovery, protection, and console search

These are separate concerns:

- **Permissions:** what the connector can access at the provider.
- **Discovery filter:** which candidate assets appear in discovery responses.
- **Protection filter:** which files enumeration/monitoring submits within a protected asset; configured through the [protection profile](../../operations/protection-filters.md).
- **Console table filter:** which already-returned rows the operator sees.

Hiding an asset from discovery does not delete or disable an existing protected scope, cancel queued scans, or change content reads/monitoring. A manual selector is not an authorization bypass: it is still subject to provider permissions and existing adapter scope restrictions, but discovery selection alone does not prohibit its use.

The discovery filter is applied to every provider page and cannot be overridden by table search parameters. A filtered page can be empty with a continuation cursor; clients must continue until the cursor is exhausted. Status/error responses retain their meaning. A failed discovery is not an empty successful inventory.

After deploying changed rules, restart browsing at the first page and request a full metadata discovery refresh. Previously cached inventory/counts can remain until a complete successful refresh reconciles them. That refresh does not start scans or change protection. Review the results with the intended credentials before using the deployment broadly.
