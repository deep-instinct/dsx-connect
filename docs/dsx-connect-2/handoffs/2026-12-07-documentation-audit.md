# V2 deployment documentation content audit — December 7, 2026

## Scope and method

Reviewed the six v2 connector deployment guides, the deployment overview/core/quickstart/static-manifest path, shared credential/filter guidance, and monitoring/scan operations for consistency with the checkout. Compared chart values/templates, connector configuration and event handlers, core scope matching/admission, and the console's current controls. Queried the OCI registry for exact versions. This was a documentation review, not an end-to-end certification of each cloud deployment.

## Corrected content

| Finding | Correction |
| --- | --- |
| Provider guides had incompatible structure; SharePoint lacked a full install/verify path. | All six now use the same eight sections. Added explicit local-chart SharePoint install, Secret fields, image selection, rollout verification, and removal. |
| AWS/SharePoint source chart `2.0.0` was presented ambiguously as deployable. | Registry checks found neither tag. AWS retains verified published `0.5.60`; SharePoint explicitly uses the checkout plus a tested image. No release was invented or published by this audit. |
| Core and GCS examples mixed `2.0.20`/`2.0.42` and `2.0.10` with newer guidance. | Aligned core examples to published `2.0.45`, GCS to published `2.0.12`, and distinguished current-source/lab controls from release contents. |
| GCS initial examples enabled monitoring before event-source setup. | Initial installs are scan-only. Monitoring requires explicit bucket, matching notification topic/subscription, and a completed test-file result. |
| GCS guidance implied multi-bucket discovery established multi-bucket monitoring. | Documented the source callback's configured-bucket/prefix gate and the need to validate the exact image. |
| Console monitoring was described as a universal per-scope event-admission control. | Documented current differences: SharePoint/Jira poll enabled monitor scopes; GCS/Filesystem/S3 event callbacks may forward without consulting that state for each event. |
| Legacy filter reference claimed ordered rsync semantics and showed catch-all exclusions after includes. | Corrected to grouped include/exclude behavior with exclusions winning; removed invalid allowlist examples and linked the separate ordered v2 fields. |
| Filesystem required readers to navigate long storage recipes and a removed Source selector. | Moved recipes to linked storage setup, corrected namespace/class/credential examples, and described API discovery sources separately from console filters. |
| Some credential advice implied permanent AWS keys were necessary. | Distinguished expiring environment credentials, SDK refreshable providers, and the chart's current unconditional key-Secret projection. |
| Documentation links generated warnings across shared GCS and artifact references. | Fixed relative paths and replaced links to generated local artifacts with paths; strict MkDocs build now passes. |

## Validation

- Common eight-section sequence checked for all six connector guides.
- YAML examples checked for duplicate keys; JSON examples parsed.
- Fifteen Helm values overlays rendered and parsed: AWS 4, Filesystem 3, GCS 5, Azure 1, SharePoint 1, Jira 1.
- Rendering used downloaded published charts: AWS `0.5.60`, Filesystem `2.0.8`, GCS `2.0.12`, Azure `2.0.2`, Jira `2.0.0`. SharePoint used the local source chart `2.0.0`.
- `mkdocs build --strict` passed without warnings. Informational notes about legacy navigation/content outside this audit can remain.
- Checked 2,650 generated local links/anchors across 16 deployment/reference/operation pages: no failures.
- Render/build checks do not prove credentials, provider permissions, network reachability, CSI installation, or runtime event delivery. No cloud resources, test files, or scan workloads were changed by this audit.

## Engineering follow-ups exposed by the review

1. Define and enforce per-scope admission consistently for provider-driven GCS/Filesystem/S3 events. A monitoring UI switch alone must not be advertised as a universal event-source stop control until the adapters/core honor it.
2. Provide an explicit multi-bucket monitoring implementation/contract if one GCS connector is intended to monitor every discovered bucket.
3. Publish intended AWS/SharePoint release artifacts and record tested image/chart capability matrices; avoid equating source version bumps with published functionality.
4. Complete Azure scope-aware enumeration and Event Grid subscription handling before claiming multi-container continuous protection.
5. Supply a complete AWS role/service-account chart path before documenting keyless Kubernetes deployment as an out-of-box option.

These remain product work; the documentation now exposes their current boundaries rather than hiding them.
