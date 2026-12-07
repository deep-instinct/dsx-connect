# Deploy DSX-Connect 2

Deploy DSX-Connect into your Kubernetes environment, connect it to a Deep Instinct DSXA scanner, and add the repository connectors you want to protect. Start with one repository and a small scan before enabling scheduled scans or monitoring across more assets.

## What you will deploy

| Component | Purpose |
| --- | --- |
| Core API and Operator Console | Configure integrations and protection, start scans, and review results |
| PostgreSQL | Store configuration, jobs, and results |
| RabbitMQ and workers | Queue and process reads, scans, results, and configured follow-up actions |
| Repository connectors | Discover assets and provide repository-specific reads, monitoring, and remediation where supported |
| DSXA scanner | Analyze file content; it can run separately from the core cluster |

Install the core and connectors as separate releases. This lets you configure credentials and scale each connector independently. PostgreSQL and RabbitMQ can be deployed with the core chart for evaluation or supplied as existing services.

## 1. Plan capacity and access

Read [Resource recommendations](resource-recommendations.md) before allocating a cluster or enabling scanning. Choose CPU/memory requests and limits, storage, and an initial scan concurrency. Include DSXA in the budget if it shares the cluster.

Have the following available:

- A Kubernetes cluster, a storage class for persistent volumes, and permission to deploy into the chosen namespace.
- `kubectl` configured for that cluster and Helm with OCI registry support. For environments that do not permit Helm at deployment time, use [static manifests](static-manifests.md).
- Network access to the image registry, DSXA, PostgreSQL/RabbitMQ, and the repository APIs your connectors use.
- Repository credentials with the required visibility and actions. Review [credential visibility and permissions](connectors/credential-access.md) before granting access.
- An ingress/DNS/TLS plan if operators or applications will access the service outside the cluster.

For a local evaluation, Kubernetes can run in a local VM or desktop environment. Docker or Colima on the operator's workstation is not required when deploying released artifacts to a remote cluster.

## 2. Install the core and connect a scanner

Follow [Deploying DSX-Connect Core](kubernetes.md) to install the released Helm chart and configure the scanner endpoint. Use [PostgreSQL and RabbitMQ](postgres-rabbitmq.md) for persistent state, queue configuration, and existing-service connections.

Use a real DSXA endpoint to validate scanning. Stub mode is for development and does not analyze files. Keep the API at one process/replica while using the current process-local scan preparation workflow.

Before continuing, confirm that the API is healthy, the Operator Console loads, the workers can reach their queue and database, and DSXA is reachable from the scan workers.

## 3. Add a repository connector

Choose a provider in [Deploy connectors](connectors/index.md). Configure its credentials, repository boundary, persistent state where needed, and connectivity to the core. Confirm that it registers and discovers the assets expected for those credentials.

Permissions determine what the connector can access. [Discovery filters](connectors/discovery-filters.md) narrow visible inventory; they do not replace repository permissions.

## 4. Protect a test asset and validate a scan

In the Operator Console, open **Assets → Protected Assets**, select a test asset, and assign a protection profile. Review its actions before starting a small scan: profiles can include remediation that changes repository content.

Check the job in **Scan Results** and verify the target, completion state, and findings. Discovery and a healthy connector alone do not establish that files can be read and scanned.

For ongoing coverage, configure a schedule or enable monitoring where supported. Monitoring also needs the connector's provider event source or polling configuration. Validate it with a new test file; enabling the switch alone does not prove event delivery or scan historical files.

## 5. Prepare for broader use

Validate backups and restore procedures, persistent storage, secrets management, TLS and access controls, log retention, and resource limits. Watch queue age, scan duration, disk space, and DSXA health while increasing load gradually. Connector and scanner capacity must grow with worker concurrency.

Use [Connectors and scans](../operations/connectors-and-scans.md) for day-to-day operation and the [Console Guide](../../console-guide/index.md) for the operator workflow. Local builds and developer scripts are covered separately in [Development deployment](development.md).
