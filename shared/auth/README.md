# Shared authentication

This package supplies authentication to repository clients and DSX service
connections. It has no imports from connector or control-plane implementations.
Authentication instances belong to a particular identity and destination; do not
share their caches or credentials between repository and DSX connections.

## Contracts and composition

- `TokenProvider.get_token(scopes)` returns an `AccessToken` and owns acquisition,
  renewal and caching. `close()` releases resources. Token reprs omit the token.
- `RequestAuthenticator.headers(method, url, body)` applies an authentication
  scheme. `requires_body` declares whether signing needs the actual request body.
- `authenticated_async_client(authenticator, origin, ...)` composes an HTTP client,
  binds authentication to the destination origin and removes authentication headers
  on cross-origin redirects. HMAC signs httpx's exact serialized request bytes.
- `SecretReference` resolves either an environment variable or a mounted file.
  Kubernetes Secret projection and external secret managers can supply those files.
  This module does not fetch Kubernetes Secrets or cloud vaults directly.
- `HttpAuthSettings` and `build_request_authenticator` compose header, HMAC or
  Entra bearer authentication. New mechanisms implement the contracts rather than
  adding branches to connector code.

`SdkClientAuthenticator.create_client(**kwargs)` supplies an authenticated native
SDK client. AWS S3, Google Cloud Storage and Azure Blob clients now accept this
interface and delegate their default credential construction to the shared adapters:

- `AWSSDKAuthenticator` retains boto3's standard credential chain, including static
  environment keys, profiles, role sessions and web identity. The SDK owns renewal.
- `GoogleStorageAuthenticator` uses ADC or explicitly loads a service-account or
  external-account/WIF JSON file. It supplies the resulting credential object to
  Storage without mutating global environment variables in the adapter.
- `AzureBlobAuthenticator` resolves connection-string/key sources or accepts an
  injected Azure SDK credential and account URL. The SDK owns storage signing.
  Existing connection-string, base64 and name/key fallback inputs are preserved.

The connector's storage operations do not resolve or refresh credentials. Injected
SDK clients preserve provider-specific signing; an HTTP bearer token is not a
universal SDK credential. Jira and Salesforce authentication remain to be migrated.

```python
from shared.auth.http import HeaderAuthenticator, authenticated_async_client
from shared.auth.secrets import SecretReference, SecretSource

auth = HeaderAuthenticator(
    "X-Enrollment-Token",
    SecretSource.reference(SecretReference(file="/run/secrets/dsx-enrollment")),
)
async with authenticated_async_client(auth, "https://dsx.example") as client:
    await client.post("https://dsx.example/api/v1/control-plane/connectors/register",
                      json=registration)
```

The HTTP adapter itself can also be injected as `httpx.Auth`. Prefer the composed
client when following redirects with custom credential headers. Explicit alternate
origins are reserved for callers supplying a separately acquired token, such as
SharePoint REST; the adapter never adds its default Graph token to those origins.

## Entra providers

`EntraTokenProvider` implements explicit `client_secret`, `certificate`,
`workload_identity` and `managed_identity` modes. It never silently switches modes.

- Secret and certificate references are reread when credentials are used; changing
  them invalidates both the provider and MSAL caches.
- Workload federation supplies MSAL a callable that rereads the projected assertion
  file for each token exchange. Access tokens are cached separately by scopes.
- Managed identity uses the asynchronous Azure Identity SDK. Install
  `azure-identity` when selecting this mode (included in the updated M365 image
  requirements). SDK imports are lazy, so other connectors do not require it.
- A lock prevents concurrent cache misses from issuing duplicate exchanges.
- Failures expose safe `AuthenticationError.code` values such as
  `client_secret_expired`, never raw provider responses or token contents.

MSAL is required for secret, certificate and workload federation modes. Tenant trust,
Graph permissions and admin consent are still deployment prerequisites. This
refactor does not configure an OIDC issuer or federated trust in a tenant.

## SharePoint and OneDrive configuration

Both clients accept an injected `TokenProvider`; the shared Graph base owns the
HTTP authentication. Legacy tenant/client/secret environment settings still work.
Optional common settings take precedence and use the same names for both connectors.

Example workload identity:

```dotenv
DSXCONNECTOR_REPOSITORY_AUTH__METHOD=workload_identity
DSXCONNECTOR_REPOSITORY_AUTH__TENANT_ID=<tenant-id>
DSXCONNECTOR_REPOSITORY_AUTH__CLIENT_ID=<app-client-id>
DSXCONNECTOR_REPOSITORY_AUTH__FEDERATED_TOKEN__FILE=/var/run/secrets/entra/token
```

`AZURE_TENANT_ID`, `AZURE_CLIENT_ID`, and `AZURE_FEDERATED_TOKEN_FILE` are also
fallbacks for identity/token-file fields. Select the method explicitly; the presence
of these variables alone does not change authentication mode.

Example secret mounted as a file:

```dotenv
DSXCONNECTOR_REPOSITORY_AUTH__METHOD=client_secret
DSXCONNECTOR_REPOSITORY_AUTH__TENANT_ID=<tenant-id>
DSXCONNECTOR_REPOSITORY_AUTH__CLIENT_ID=<app-client-id>
DSXCONNECTOR_REPOSITORY_AUTH__SECRET__FILE=/run/secrets/graph-client-secret
```

Example certificate:

```dotenv
DSXCONNECTOR_REPOSITORY_AUTH__METHOD=certificate
DSXCONNECTOR_REPOSITORY_AUTH__TENANT_ID=<tenant-id>
DSXCONNECTOR_REPOSITORY_AUTH__CLIENT_ID=<app-client-id>
DSXCONNECTOR_REPOSITORY_AUTH__PRIVATE_KEY__FILE=/run/secrets/graph-key.pem
DSXCONNECTOR_REPOSITORY_AUTH__CERTIFICATE_THUMBPRINT=<registered-certificate-thumbprint>
```

For managed identity, select `managed_identity` and supply its client ID for a
user-assigned identity. Inventory also needs the tenant identity in the common
settings or legacy tenant field, independently of how the access token is acquired.

Inventory cursor signing is independent of Graph credentials. By default a private
key is created atomically in `DSXCONNECTOR_DATA_DIR/inventory-cursor.key`. Rotating
Graph credentials does not invalidate inventory cursors. For multiple replicas or
persistence across pod replacements, provide a common
`DSXCONNECTOR_INVENTORY_CURSOR_SECRET` through deployment Secret settings. This key
provides cursor integrity and grants no Graph access.

## Connector to DSX

V2 registration, heartbeats and scan submissions use an injected
`RequestAuthenticator`, supplied either to `DSXConnector(control_plane_auth=...)`
or through common settings. Legacy `DSXCONNECT_ENROLLMENT_TOKEN` remains the default.

```dotenv
DSXCONNECTOR_CONTROL_PLANE_AUTH__METHOD=header
DSXCONNECTOR_CONTROL_PLANE_AUTH__HEADER_NAME=X-Enrollment-Token
DSXCONNECTOR_CONTROL_PLANE_AUTH__CREDENTIAL__FILE=/run/secrets/dsx-enrollment
```

For an existing bearer credential, use `HEADER_NAME=Authorization` and `PREFIX=Bearer `
(the trailing space is required). HMAC mode uses separate `KEY_ID` and `CREDENTIAL`
references. Entra mode takes nested `ENTRA` settings and an explicit `SCOPES` JSON
list. The target DSX server must support the selected scheme: configurable outbound
authentication does not add Entra JWT validation to the DSX server.

The old connector HMAC wrapper delegates to the shared signer. The legacy DSX
JWT enrollment exchange/cache lives in `DSXEnrollmentTokenProvider`; registration
and wire protocols are preserved. Inbound HMAC verification continues to use the
existing shared verification primitive and framework request dependency.

## Validation and rollout

Tests use mock transports and fake identity SDK responses to cover actual HTTP
headers/signatures, token expiration, concurrency, credential rotation, federation
assertion rotation, isolation, redirects and error sanitization. Real tenant and
managed-identity validation is still required. No deployment settings or running
workloads are changed by importing this library.

## GCS composition boundary

GCS repository operations require an injected `SdkClientAuthenticator`; there is no
credential selection or configuration import in `GCSClient`. Its reader, writer
and discoverer similarly require an injected repository client.

`connectors/google_cloud_storage/composition.py` is the application composition
root. `create_gcs_connections(config)` wires Storage, Asset Inventory and Pub/Sub
factories from one selected credential-file/ADC configuration. Standalone tools
and transfers use `create_gcs_client(...)` at their own composition boundaries.
Explicit credentials are passed to auxiliary SDK clients as well as Storage;
changing one connector's credential configuration does not steer other consumers
through environment changes. Configuration loading retains existing ambient Google
credential variables and never sets or removes those variables. Other legacy dev
settings continue to load through the existing development loader.

Runtime credential updates stop the Pub/Sub monitor before rebuilding repository
clients and restarting monitoring. The reader and discoverer are rebound together;
credential changes no longer leave them attached to an old storage client.
