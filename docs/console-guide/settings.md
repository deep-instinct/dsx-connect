# Settings

Open **Settings** in the console's left navigation to manage asset discovery and daily scan aggregation. These tasks run in the **Management Worker**, independently of browser visits and scan execution.

Settings are shared by the deployment and stored in PostgreSQL. They are not personal browser preferences. This page describes the current controls and defaults; an existing deployment may have earlier controls or different saved values.

## Before you begin

To persist settings and process background work, use a PostgreSQL control plane and a running Management Worker. In a Helm deployment, enable the worker with:

```yaml
workers:
  management:
    enabled: true
    replicaCount: 1
```

See [Deploying the DSX-Connect Core](../dsx-connect-2/deployment/kubernetes.md) for deployment configuration. Settings does not install a worker or change its replica count.

## Management Worker health

The first card shows how many Management Workers have reported a heartbeat within the last **30 seconds**. One worker runs two independent tasks:

- **Discovery** refreshes asset inventory and processes first-online and manual refresh requests.
- **Daily aggregation** builds and refreshes retained scan summaries.

A healthy worker can still report a discovery error for an individual connector. Check the connector's discovery status and the aggregate task's status separately. Discovery concurrency and aggregation batch size are also separate controls.

## Daily scan aggregates

Daily aggregates retain reporting facts separately from detailed scan results. Each summary covers **one connector and one UTC calendar day**, called a **connector-day** on this page.

Summaries include completed scan and verdict counts, file types, successful quarantine counts, file-type policy matches, terminal job counts, and daily timing statistics. Timing summaries retain sample count, sum, minimum, median, p95, p99, and maximum for scan worker time, DSXA scan time, and completed-job duration.

### Aggregate controls

| Control | Default | Allowed values | Effect |
| --- | --- | --- | --- |
| **Enable daily aggregation** | Enabled | On / off | Runs the initial backfill and refreshes queued summaries. Turning it off preserves saved summaries and queued work; discovery continues. |
| **Live-day refresh interval (minutes)** | 5 | 0.5–1,440 | Delays newly queued work for the current UTC day so active results can be summarized together. Closed days affected by late results are queued for processing without this live-day delay. |
| **Connector-days per pass** | 1 | 1–10 | Limits how many queued connector-day summaries the aggregation task processes before its next wait. It does not set scan-worker concurrency. |

Choose **Save aggregate settings** to save this group. Changes apply to subsequent work; an active operation finishes safely. Changing these controls does not change scan schedules or the Dashboard time-range selector.

### Read the aggregate status

| Status | Meaning |
| --- | --- |
| **Initial backfill in progress** | Existing results are being prepared in checkpointed batches of up to 5,000 items. A restart resumes from the saved position. Summary processing begins after this initial preparation completes. |
| **Initial backfill complete** | Initial preparation finished. Late or new results can still create pending work. |
| **Stored connector-days** | Number of saved connector/day combinations, not the number of elapsed days or files. Three connectors with results on the same day can produce three summaries. |
| **Pending** | Connector-days queued for refresh. A live-day entry may be waiting for its refresh interval. |
| **Running** | The task is building a summary. |
| **Idle** | No summary is currently being built. This can coexist with pending work that is not due yet. |
| **Error** | An attempt failed. Queued work remains available for retry; discovery can continue independently. |
| **Last completed** | Time of the most recent successful summary operation. |

A completed summary is replaced when late results or corrections affect its day; refreshing it does not add the same scans again. If a completion moves to another UTC day, both days are queued for correction.

### Dashboard history and retention

For **7-day and 30-day** views, ready closed-day summaries supply additive dashboard counts, including verdicts, file types, quarantine and policy counts, and terminal jobs. Detailed results supply today's counts and any day whose summaries are not ready yet.

The **1-day hourly view**, range-wide timing percentiles, and continuous-backlog rate calculations still use detailed results. Exact daily percentiles are saved per connector, but daily p95 or p99 values cannot be averaged into a correct percentile for a longer period.

!!! note "No automatic purging in 2.0.44"
    This release does not delete detailed results or protection audit history. Daily summaries are retained independently, with no automatic expiry in this iteration. A future retention task must establish reporting coverage before deleting details, including support for the metrics that still depend on those details.

If details are removed outside the worker, a safeguard prevents a partial rebuild from overwriting an existing summary. Settings reports affected connector-days as having removed details. Investigate the missing source data before attempting recovery; this is not a normal backfill status.

## Discovery policy

Discovery lists the locations exposed by a connector, such as storage buckets, containers, or supported configured selectors. It does not scan every file, assign protection profiles, or enable repository monitoring.

### Discovery controls

| Control | Default | Allowed values | Effect |
| --- | --- | --- | --- |
| **Enable periodic discovery** | Enabled | On / off | Enables routine inventory refreshes. First-online and manual requests remain available when periodic discovery is paused. |
| **Refresh interval (minutes)** | 5 | 0.5–1,440 | Sets the interval between routine refresh attempts, including after a failed attempt. There is no separate retry timer. |
| **Concurrent connectors per worker** | 2 | 1–16 | Limits simultaneous connector discovery operations in each Management Worker. It does not change the number of scan workers. |
| **Pages per connector per pass** | 10 | 1–100 | Bounds each discovery pass. Each page requests up to 1,000 assets. A longer listing saves its cursor and continues in a later pass. |
| **Request timeout (seconds)** | 10 | 1–60 | Limits how long an individual connector discovery request waits for a response. |

Choose **Save settings** below the discovery controls to save this group. It is independent of **Save aggregate settings**.

Concurrency is **per worker**. With multiple Management Worker replicas, aggregate connector concurrency can increase, while database locks prevent overlapping discovery walks for the same connector.

### What starts discovery?

Discovery can start when:

- A connector first registers, or returns after its registration lease has expired.
- Its periodic refresh becomes due.
- An operator queues a manual refresh.

The discovery coordinator checks for work approximately every **five seconds**. A request can wait for a free connector slot; it is not a promise of immediate completion.

Incomplete or failed listings retain the last known inventory. Only a complete listing can mark previously discovered locations as no longer returned by discovery. A configured selector remains a known location while its scope exists, even when enumeration is unavailable.

## Refresh discovery manually

1. In **Discovery health and requests**, choose a connector, or leave **All connectors** selected.
2. Choose **Refresh discovery**.
3. Confirm the queued message, then watch **Requested refresh**, **State**, and the attempt/completion times.

The connector selector filters the status table and targets the action. **All connectors** queues requests only for eligible connectors that are enabled and advertise discovery support. The action is unavailable when the selected set contains no eligible connectors.

**Refresh discovery** queues durable backend work and returns before discovery finishes. It also works while periodic discovery is paused. A failed requested refresh finishes with an error. If periodic discovery is enabled, the next configured interval provides the next attempt. If it is paused, another manual or first-online request is needed. A newer manual request starts a new walk rather than being consumed by older work finishing. Partial listings keep their continuation cursor and continue as unfinished work, even if periodic discovery is paused.

### Status refresh is a different control

The small animated **refresh button** beside the connector selector reloads Settings status only. It does not request connector discovery. The page also polls status every **10 seconds** while visible and pauses polling when hidden.

The button's progress animation indicates the next status poll; its spinning icon indicates the status request is in progress. Neither animation means a connector is continuously discovering assets. Use the discovery task's active refresh count and the per-connector rows to see actual work.

## Read connector discovery status

| State | Meaning |
| --- | --- |
| **Pending** | No recorded discovery status is available yet. |
| **Refreshing** | A discovery pass is underway. |
| **Partial** | The pass saved a continuation cursor. More pages remain. |
| **Complete** | The most recent full listing completed successfully. |
| **Error** | Discovery failed. The last known inventory is retained. Another attempt waits for the next periodic refresh or a new explicit request. |
| **Unsupported** | Full asset discovery is unavailable, or the connector returned only configured assets. |
| **Disabled** | The connector is disabled; previously known inventory is retained. |

**Last attempt** records the latest pass or attempt. **Last complete** records the latest successful full listing and can remain unchanged while later attempts fail. **Failures** counts consecutive failures; a successful completion resets it. **Requested refresh** describes the latest queued request and its outcome, independently of periodic work.

A completed discovery listing confirms what was enumerated at that time. It does not prove ongoing connector health, successful file reads, or successful scans.

## Understand inventory counts

The Dashboard distinguishes **known** and **discovered** assets:

- **Known assets** combine discovered locations and configured selectors, counted once per connector and normalized selector.
- **Discovered assets** are locations confirmed by enumeration and currently present in the discovery inventory.
- **Protected assets** are known assets with matching enabled protection on an enabled connector.

**Known = Protected + Unprotected.** Scheduled scan and Monitoring are potentially overlapping subsets of Protected.

A configured Jira scope can count as known and protected even when discovery has not enumerated it. Scope-configuration counts and asset counts need not match: scopes can overlap or cover multiple locations. See [Connector and Asset Model](../core-concepts/connectors-and-assets.md).

## Time zones and saved changes

Daily summaries use **UTC calendar-day boundaries**, regardless of the operator's local time zone. Settings attempt and completion times display in the browser's local time zone, with a zone label. A local evening can therefore belong to the next UTC reporting day.

Each settings group has its own revision. Saving changed values creates an audit record; saving identical values does not create a new revision. Status polling preserves unsaved edits.

If another operator saves the same group first, your save is rejected rather than overwriting their changes. Preserve any values you still intend to apply, reload the page to obtain the latest revision, review the current settings, and reapply your changes. The status refresh button alone does not discard your unsaved edits or resolve a stale revision.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| No healthy Management Worker | Ask the deployment operator to check the worker, PostgreSQL connectivity, and recent worker logs. Requests can remain queued until a worker is available. |
| Worker healthy, one connector in Error | Inspect that connector's discovery detail, endpoint, credentials, and discovery support. A worker heartbeat does not confirm repository access. |
| Last complete looks old | Compare it with Last attempt, State, Failures, and queued requests. A failed or partial attempt preserves the earlier completion time. |
| Aggregate backlog is growing | Check whether initial backfill is still running, aggregation is enabled, and the task reports an error. Increase connector-days per pass cautiously if the database has capacity. |
| Refresh requested but not complete | Check worker health, available connector slots, and per-connector state. Refresh discovery is a queued action. |
| Save rejected | Check field limits and whether another operator changed the settings revision. |

For scan schedules, scan execution, and result inspection, continue with [Operating Connectors and Scans](../dsx-connect-2/operations/connectors-and-scans.md).
