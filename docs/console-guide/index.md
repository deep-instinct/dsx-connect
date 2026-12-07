# Console Guide

The DSX-Connect Operator Console brings connector health, asset protection, scan results, and management settings into one interface. Open the console from your deployment's `/api/v1/ui/` address and use the left navigation to choose a page.

This guide documents the DSX-Connect 2 console. Start with [Settings](settings.md) to understand background discovery, daily scan aggregates, and the controls that govern those tasks.

## Find the right page

| Console page | Use it to |
| --- | --- |
| Dashboard | Review protection coverage, scan activity, timing, and connector health; build a report for the selected period and connectors. |
| Assets → Connectors | Inspect registered connectors and their health, capabilities, and instances. |
| Assets → Protected Assets | Discover known locations, assign protection profiles, configure scan schedules, and start scans. |
| Scan Results | Inspect jobs and findings, request cancellation, compare selected jobs, and export a comparison. |
| Applications | Review application identities, grants, and attribution. |
| Protection Profiles | Manage the policies applied to protected scopes. |
| [Settings](settings.md) | Tune discovery and daily aggregation, inspect management health, and request discovery refreshes. |

For connector and scan procedures, see [Operating Connectors and Scans](../dsx-connect-2/operations/connectors-and-scans.md). Installation, repository credentials, and connector deployment belong to the [Deployment guide](../dsx-connect-2/deployment/index.md).

## Controls and actions

Table controls, such as filters, refresh, and polling, sit together on the left. Actions, such as comparison and export, form a separate group on the right. Checkbox filter pickers apply their selections only after **Apply filters**; **Cancel** leaves the applied filter unchanged.

The sidebar's refresh icon checks **DSXA reachability** only. Each page has its own refresh controls. A reachable scanner does not, by itself, confirm connector access or successful scans.

The Protected Assets footer uses compact **15 / 30** page-size choices on the left and page navigation on the right. Discovery is cursor-based: page buttons show visited pages and the next reachable page, rather than an invented total or last-page number. The visible row range stays on one line.
