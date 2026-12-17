# Azure Blob Event Grid monitoring

Path: BlobCreated -> Event Grid subscription -> private Storage Queue -> Azure
connector in GKE -> protected-scope scan/policy/remediation.

The queue consumer uses the existing AZURE_STORAGE_CONNECTION_STRING Secret. It
requires azure-storage-queue and the following connector settings:

- DSXCONNECTOR_MONITOR=true
- DSXCONNECTOR_AZURE_EVENT_QUEUE=dsx-connect-blob-events
- DSXCONNECTOR_AZURE_EVENT_POISON_QUEUE=dsx-connect-blob-events-poison
- DSXCONNECTOR_AZURE_EVENT_SOURCE_RESOURCE_ID=the storage account ARM ID
- DSXCONNECTOR_AZURE_MONITOR_INTERVAL_SECONDS=5

Create both queues in the same account before enabling the consumer. Queue names
and source resource ID are configuration; credentials remain only in the existing
Kubernetes Secret. No public webhook endpoint is needed.

[eventgrid-staging.json](eventgrid-staging.json) is the Event Grid subscription
body for lg-test-01/staging. Replace REPLACE_STORAGE_ACCOUNT_RESOURCE_ID with the
actual ARM ID and PUT it at:

`<account-resource-id>/providers/Microsoft.EventGrid/eventSubscriptions/dsx-connect-lg-test-01-staging?api-version=2025-02-15`

The subscription delivers BlobCreated only for staging, excluding its root
quarantine directory. Queue messages live for seven days, allowing the lab's
nightly/weekend pause without running a queue consumer. Event Grid delivery retry
is limited to 24 hours; a prolonged failure to deliver into the queue needs
operator intervention. An existing BlobCreated event subscription is not evidence
that file scanning occurred: verify a connector_monitor job and final blob location.

The consumer validates account/ARM source, chooses only enabled monitor scopes,
checks asset-relative selection, and excludes quarantine before enqueue. A durable
SQLite event ledger in DSXCONNECTOR_DATA_DIR suppresses repeated accepted events
across restarts. Delivery remains at least once: a crash between scan acceptance
and ledger commit may duplicate a scan. Queue messages are acknowledged only after
accepted scans or deliberate filtering; temporary enqueue failures leave them for
retry. Malformed/unexpected messages are preserved in the poison queue for seven
days. Check poison messages and connector logs when troubleshooting.

Changing a scope to full_scan disables automatic scans for that scope. Queue
consumption continues and acknowledges out-of-scope events, so enabling monitoring
does not perform a historical full scan. Manual/scheduled scans remain available.
The Event Grid subscription is limited to staging; additional monitored prefixes
need a corresponding subscription/filter update.

References:
[Azure CLI event subscriptions](https://learn.microsoft.com/en-us/cli/azure/eventgrid/event-subscription),
[Event Grid subscription schema](https://learn.microsoft.com/en-us/rest/api/eventgrid/controlplane/event-subscriptions/create-or-update),
[Python Queue client](https://learn.microsoft.com/en-us/python/api/azure-storage-queue/azure.storage.queue.aio.queueclient).
