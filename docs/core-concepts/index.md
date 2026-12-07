# Core Concepts

DSX-Connect 2 is a control plane for protecting and governing files across repositories. It separates repository integration, protection scope, application identity, scanning, policy, remediation, and delivery.

This section describes the v2 model. For the original DSX-Connect architecture and connector API, see the [DSX-Connect v1 concepts](../concepts/architecture.md).

## The v2 model

- **Connectors** integrate repository and platform boundaries with the control plane.
- **Assets** identify repository locations and the files that can be governed.
- **Protected scopes** define which assets are monitored, scanned, or governed.
- **Applications** are virtual entities defined in DSX-Connect that map real callers to permitted actions, destinations, and attribution, so their file activity can be managed and tracked.
- **Jobs and events** carry durable discovery, scanning, and policy state.
- **Policies and dispositions** determine what happens to a file after evaluation.

## Three protection modes

DSX-Connect 2 supports three related operating modes:

1. **[Repository monitoring](repository-monitoring.md)** evaluates content as changes are detected.
2. **[Full repository scans](repository-full-scan.md)** enumerate and evaluate existing content in a protected scope.
3. **[Governed file movement](governed-file-movement.md)** applies scanning, policy, and delivery controls to application uploads and transfers.

The **DSX-Connect File Workflows** section contains the three pages above, with diagrams highlighting each path through the architecture. Start with [DSX-Connect 2 Architecture](architecture.md), [Connector and Asset Model](connectors-and-assets.md), and [Application Identity and Attribution](../dsx-connect-2/concepts/application-identity-and-attribution.md) to understand the concepts those workflows use.


## From repository access to protection

A connector supplies repository access and advertises capabilities such as discovery, enumeration, reads, monitoring, and remediation. Supported boundaries vary by provider and release: an account or tenant-wide integration is a model, not a guarantee that every connector can discover or monitor an entire platform. Consult the [connector deployment guides](../dsx-connect-2/deployment/connectors/index.md) for the tested boundary and current limitations.

Discovery exposes accessible assets; it does not automatically protect them. Operators select assets, assign protection profiles, and use bulk actions or individual exceptions as needed. Profiles govern filters, policy decisions, and supported remediation such as detect-only, quarantine, or deletion. Connector defaults can help with new assignments; existing protected assets retain their assigned profiles. See [Operating connectors and scans](../dsx-connect-2/operations/connectors-and-scans.md) and [Protection filters](../dsx-connect-2/operations/protection-filters.md).

## Registration and durable execution

Connectors self-register with a platform identifier, stable boundary key, instance identity, endpoint, capabilities, and health lease. Heartbeats let the console distinguish active instances from stale or offline ones. Instances representing the same platform boundary can belong to one integration, but each concurrent instance needs its own identity. [General connector configuration](../dsx-connect-2/deployment/connectors/general.md) explains the settings.

PostgreSQL stores control-plane, job, and item state. RabbitMQ dispatches work to relay, scan, policy, remediation, result-sink, and DIANNA processing components. Durable state and queues support recovery after a process restart; recovery still depends on the configured persistence and retry behavior. Manual scans, schedules, and supported repository events enter the same execution pipeline. See [Architecture](architecture.md) for component responsibilities and deployment profiles.

## Team responsibilities

Application and repository teams own their applications and data locations. Platform teams deploy services, configure networking and identity, and manage repository access. Security operators select protection scopes, profiles, remediation posture, and reporting needs. This separation describes operational responsibilities; it does not imply console role-based access controls are implemented.

Result emission and external forwarding have their own boundaries. Use the [Result Sink Model](../architecture-vnext/design/models/result-sink-model.md) for event contracts and the [forwarding examples](../architecture-vnext/design/result-sink-examples.md) for collector patterns. Proposed result-event features are identified in those references.

## How the current model differs from v1

| Area | DSX-Connect v1 | Current DSX-Connect model |
| --- | --- | --- |
| Repository boundary | Often one configured bucket, path, or repository per connector. | An integration can expose multiple assets where the adapter supports it. |
| Protection choices | Primarily connector deployment settings. | Protected assets and profiles managed in the control plane, with provider-specific deployment settings still required. |
| Operational state | Connector and core workflows. | Explicit integrations, live instances, protected scopes, durable jobs and item stages. |
| Monitoring | Repository-specific events or watchers. | Repository-specific events or polling feeding the job pipeline; coverage and gating still vary by connector. |
| Deployment | Legacy core and connector configuration. | API, PostgreSQL, RabbitMQ, independently sized workers, and separately deployed connectors. |

Use the main documentation for the current platform and the **DSX-Connect v1** section for legacy deployments. Internal package and script names may still include `dsx_connect_v2` or `dsx-connect-v2`.

## Choose the next guide

- **Deploy:** start with [Getting Started](../dsx-connect-2/deployment/kubernetes-quickstart.md), [resource recommendations](../dsx-connect-2/deployment/resource-recommendations.md), and the [deployment overview](../dsx-connect-2/deployment/index.md).
- **Operate:** use [connectors and scans](../dsx-connect-2/operations/connectors-and-scans.md), [quarantine and remediation](../operations/quarantine-and-remediation.md), or [benchmarking](../dsx-connect-2/operations/benchmarking.md).
- **Develop:** use [local builds and testing](../dsx-connect-2/deployment/development.md), the [build and release workflow](../dsx-connect-2/build-and-release-workflow.md), and [packaging releases](../dsx-connect-2/packaging-releases.md).
