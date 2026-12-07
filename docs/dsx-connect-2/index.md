# DSX-Connect Documentation

The current platform documentation is organized by task rather than in a separate version menu. Use **DSX-Connect v1** in the navigation for legacy deployments.

## Concepts and architecture

- [Core Concepts overview](../core-concepts/index.md) explains integrations, assets, protection profiles, durable execution, team responsibilities, and differences from v1.
- [Architecture](../core-concepts/architecture.md) describes the API, PostgreSQL, RabbitMQ, workers, and deployment profiles.
- [Connector and Asset Model](../core-concepts/connectors-and-assets.md) explains repository boundaries and protection.
- [Result Sink Model](../architecture-vnext/design/models/result-sink-model.md), [forwarding examples](../architecture-vnext/design/result-sink-examples.md), and the [architecture decision](../architecture-vnext/adr/adr-011-result-sink-and-external-forwarding.md) are under **Reference > Result Events**.

## Deployment

- [Getting Started](deployment/kubernetes-quickstart.md)
- [Deployment overview](deployment/index.md)
- [Resource recommendations](deployment/resource-recommendations.md)
- [Core deployment](deployment/kubernetes.md)
- [Connector deployment](deployment/connectors/index.md)

## Operations

- [Operating connectors and scans](operations/connectors-and-scans.md)
- [Quarantine and remediation](../operations/quarantine-and-remediation.md)
- [Running benchmarks](operations/benchmarking.md)
- [Benchmark results deck](operations/dsx-connect-2-benchmark-results-deck.md)

## Development

- [Local builds and testing](deployment/development.md)
- [Build and release workflow](build-and-release-workflow.md)
- [Packaging releases](packaging-releases.md)

Existing links to these guides remain valid.
