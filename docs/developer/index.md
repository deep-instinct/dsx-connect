# Developer's Guide

This section covers developing and releasing DSX-Connect, as well as integrating DSX scanning into applications and services.

## Build and release DSX-Connect

- [Local builds and testing](../dsx-connect-2/deployment/development.md): build images and validate API-only or full-stack development deployments.
- [Build and release workflow](../dsx-connect-2/build-and-release-workflow.md): version inputs, validation, CI configuration, and release sequence.
- [Packaging releases](../dsx-connect-2/packaging-releases.md): image and Helm artifacts, publication, and upgrade checklists.

## Application integration

- [DSXA SDK](dsxa-sdk.md)
- [Python SDK calls](sdk/python.md)
- [Swift SDK calls](sdk/swift.md)
- [JavaScript SDK calls](sdk/javascript.md)

## Typical integration patterns

1. Backend service scans files from disk after upload or ingestion.
2. Web/API backend scans upload bytes or streams before persistence.
3. Worker jobs scan files in parallel with bounded concurrency.

## Design goals

- Reuse SDK clients/sessions for connection pooling efficiency.
- Keep concurrency in the application layer (bounded and observable).
- Standardize request headers, auth, and error handling through SDKs.
