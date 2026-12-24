import asyncio
import sys
from types import SimpleNamespace

import httpx
import pytest

from shared.auth.contracts import AccessToken, AuthenticationError
from shared.auth.entra import EntraAuthSettings, EntraTokenProvider
from shared.auth.hmac import verify_hmac
from shared.auth.http import BearerAuthenticator, HeaderAuthenticator, HmacAuthenticator, HttpxAuthentication
from shared.auth.secrets import SecretReference, SecretSource


@pytest.mark.asyncio
async def test_secret_reference_rotation_and_safe_reprs(tmp_path, monkeypatch):
    path = tmp_path / "credential"
    path.write_text("first-secret\n")
    auth = HeaderAuthenticator("X-Enrollment-Token", SecretSource.reference(SecretReference(file=str(path))))
    assert await auth.headers("GET", "http://dsx") == {"X-Enrollment-Token": "first-secret"}
    path.write_text("second-secret\n")
    assert (await auth.headers("GET", "http://dsx"))["X-Enrollment-Token"] == "second-secret"
    assert "second-secret" not in repr(auth)
    monkeypatch.setenv("AUTH_TEST_SECRET", "env-secret")
    assert SecretReference(env="AUTH_TEST_SECRET").read() == "env-secret"
    with pytest.raises(AuthenticationError, match="secret_reference_empty"):
        SecretReference(env="AUTH_MISSING_SECRET").read()
    path.unlink()
    with pytest.raises(AuthenticationError) as exc:
        await auth.headers("GET", "http://dsx")
    assert str(path) not in str(exc.value)
    assert "value" not in repr(AccessToken("sensitive-token-value", 12345))


@pytest.mark.asyncio
async def test_hmac_signs_exact_httpx_json_body_and_query():
    auth = HmacAuthenticator(SecretSource.literal("kid"), SecretSource.literal("hmac-secret"))

    def handle(request):
        assert verify_hmac(request.method, request.url.raw_path.decode(), request.content,
                           request.headers["Authorization"], lambda kid: "hmac-secret" if kid == "kid" else None) == "kid"
        return httpx.Response(200)

    async with httpx.AsyncClient(auth=HttpxAuthentication(auth, "https://dsx.example"),
                                transport=httpx.MockTransport(handle)) as client:
        await client.post("https://dsx.example/jobs?limit=2", json={"text": "café", "count": 2})


@pytest.mark.asyncio
async def test_http_auth_is_bound_to_destination_and_redirect_does_not_leak():
    calls = []
    auth = HeaderAuthenticator("Authorization", SecretSource.literal("sensitive"), prefix="Bearer ")

    def handle(request):
        calls.append(request)
        if request.url.host == "graph.example":
            assert request.headers["Authorization"] == "Bearer sensitive"
            return httpx.Response(302, headers={"Location": "https://download.example/file"})
        assert "Authorization" not in request.headers
        return httpx.Response(200)

    async with httpx.AsyncClient(auth=HttpxAuthentication(auth, "https://graph.example"),
                                transport=httpx.MockTransport(handle)) as client:
        await client.get("https://graph.example/content", follow_redirects=True)
        with pytest.raises(AuthenticationError, match="origin_mismatch"):
            await client.get("https://untrusted.example/")
    assert len(calls) == 2


def msal_stub(monkeypatch, acquire):
    instances = []

    class App:
        def __init__(self, client_id, **kwargs):
            self.client_id, self.options = client_id, kwargs
            self.calls = []
            instances.append(self)

        def acquire_token_for_client(self, scopes):
            self.calls.append(scopes)
            return acquire(self, scopes)

    monkeypatch.setitem(sys.modules, "msal", SimpleNamespace(ConfidentialClientApplication=App))
    return instances


@pytest.mark.asyncio
async def test_token_cache_refresh_concurrency_audience_and_identity(monkeypatch):
    import shared.auth.entra as entra
    now = [1000]
    monkeypatch.setattr(entra, "time", SimpleNamespace(time=lambda: now[0]))
    apps = msal_stub(monkeypatch, lambda app, scopes: {"access_token": app.client_id + ":" + scopes[0], "expires_in": 120})
    provider = EntraTokenProvider(EntraAuthSettings(tenant_id="tenant", client_id="client"), legacy_secret="secret")
    results = await asyncio.gather(*(provider.get_token(["graph"]) for _ in range(20)))
    assert len(apps) == 1 and len(apps[0].calls) == 1
    assert all(t.token == "client:graph" for t in results)
    await provider.get_token(["sharepoint"])
    assert len(apps[0].calls) == 2
    now[0] += 61
    await provider.get_token(["graph"])
    assert len(apps[0].calls) == 3
    other = EntraTokenProvider(EntraAuthSettings(tenant_id="another", client_id="other"), legacy_secret="different")
    assert (await other.get_token(["graph"])).token == "other:graph"
    assert apps[1].options["authority"].endswith("/another")


@pytest.mark.asyncio
async def test_secret_rotation_invalidates_both_caches(monkeypatch, tmp_path):
    path = tmp_path / "secret"
    path.write_text("first")
    apps = msal_stub(monkeypatch, lambda app, scopes: {"access_token": app.options["client_credential"], "expires_in": 3600})
    provider = EntraTokenProvider(EntraAuthSettings(tenant_id="tenant", client_id="client", secret=SecretReference(file=str(path))))
    assert (await provider.get_token(["graph"])).token == "first"
    path.write_text("rotated")
    assert (await provider.get_token(["graph"])).token == "rotated"
    assert len(apps) == 2


@pytest.mark.asyncio
async def test_federated_assertion_is_reread_on_exchange(monkeypatch, tmp_path):
    import shared.auth.entra as entra
    now = [1000]
    monkeypatch.setattr(entra, "time", SimpleNamespace(time=lambda: now[0]))
    path = tmp_path / "projected-token"
    path.write_text("assertion-one")
    apps = msal_stub(monkeypatch, lambda app, scopes: {
        "access_token": app.options["client_credential"]["client_assertion"](), "expires_in": 120,
    })
    provider = EntraTokenProvider(EntraAuthSettings(method="workload_identity", tenant_id="tenant", client_id="client",
                                                 federated_token=SecretReference(file=str(path))))
    assert (await provider.get_token(["graph"])).token == "assertion-one"
    path.write_text("assertion-two")
    now[0] += 61
    assert (await provider.get_token(["graph"])).token == "assertion-two"
    assert len(apps) == 1


@pytest.mark.asyncio
async def test_certificate_is_loaded_by_provider(monkeypatch, tmp_path):
    path = tmp_path / "key.pem"
    path.write_text("private-key-material")
    apps = msal_stub(monkeypatch, lambda app, scopes: {"access_token": "certificate-token", "expires_in": 3600})
    provider = EntraTokenProvider(EntraAuthSettings(method="certificate", tenant_id="tenant", client_id="client",
                                                 private_key=SecretReference(file=str(path)), certificate_thumbprint="thumbprint"))
    await provider.get_token(["graph"])
    assert apps[0].options["client_credential"] == {"private_key": "private-key-material", "thumbprint": "thumbprint"}


@pytest.mark.asyncio
async def test_provider_errors_are_sanitized_and_do_not_fall_back(monkeypatch):
    msal_stub(monkeypatch, lambda app, scopes: {"error": "invalid_client", "error_description": "SECRET", "error_codes": [7000222]})
    provider = EntraTokenProvider(EntraAuthSettings(tenant_id="tenant", client_id="client"), legacy_secret="SECRET")
    with pytest.raises(AuthenticationError, match="client_secret_expired") as exc:
        await provider.get_token(["graph"])
    assert "SECRET" not in str(exc.value)
    missing_wif = EntraTokenProvider(EntraAuthSettings(method="workload_identity", tenant_id="tenant", client_id="client"), legacy_secret="SECRET")
    monkeypatch.delenv("AZURE_FEDERATED_TOKEN_FILE", raising=False)
    with pytest.raises(AuthenticationError, match="federated_token_reference_missing"):
        await missing_wif.get_token(["graph"])


@pytest.mark.asyncio
async def test_custom_enrollment_header_not_forwarded_on_redirect():
    from shared.auth.http import authenticated_async_client
    requests = []

    def handle(request):
        requests.append(request)
        if request.url.host == "dsx.example":
            return httpx.Response(302, headers={"Location": "https://other.example/path"})
        assert "X-Enrollment-Token" not in request.headers
        return httpx.Response(200)

    auth = HeaderAuthenticator("X-Enrollment-Token", SecretSource.literal("secret"))
    async with authenticated_async_client(auth, "https://dsx.example", transport=httpx.MockTransport(handle)) as client:
        await client.get("https://dsx.example/path", follow_redirects=True)
    assert len(requests) == 2


@pytest.mark.asyncio
async def test_managed_identity_uses_explicit_sdk_and_closes(monkeypatch):
    from shared.auth import entra
    created = []

    class Credential:
        def __init__(self, **kwargs):
            self.options, self.closed = kwargs, False
            created.append(self)

        async def get_token(self, *scopes):
            assert scopes == ("graph",)
            return SimpleNamespace(token="managed-token", expires_on=9999999999)

        async def close(self):
            self.closed = True

    real_import = entra.importlib.import_module
    monkeypatch.setattr(entra.importlib, "import_module", lambda name: SimpleNamespace(ManagedIdentityCredential=Credential)
                        if name == "azure.identity.aio" else real_import(name))
    provider = EntraTokenProvider(EntraAuthSettings(method="managed_identity", client_id="managed-client"))
    assert (await provider.get_token(["graph"])).token == "managed-token"
    assert created[0].options["client_id"] == "managed-client"
    await provider.close()
    assert created[0].closed
