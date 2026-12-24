
import httpx
import pytest

from shared.auth.contracts import AccessToken
from shared.auth.http import HeaderAuthenticator
from shared.auth.secrets import SecretSource
from shared.graph.base import MSGraphClientBase


class FakeTokenProvider:
    def __init__(self):
        self.calls, self.closed = [], False

    async def get_token(self, scopes):
        self.calls.append(tuple(scopes))
        return AccessToken("injected-token", 9999999999)

    async def close(self):
        self.closed = True


@pytest.mark.asyncio
async def test_graph_authenticates_without_msal_or_secret(monkeypatch):
    provider = FakeTokenProvider()
    client = MSGraphClientBase(token_provider=provider)

    def handle(request):
        assert request.headers["Authorization"] == "Bearer injected-token"
        return httpx.Response(200, json={"value": []})

    session = await client.get_client()
    # Reuse the actual production Auth object with a deterministic transport.
    async with httpx.AsyncClient(auth=session.auth, transport=httpx.MockTransport(handle)) as test_client:
        await test_client.get(client.graph_url("drives/test/root"))
    assert provider.calls == [("https://graph.microsoft.com/.default",)]
    await client.close()
    assert provider.closed


@pytest.mark.asyncio
async def test_graph_explicit_sharepoint_audience_is_preserved():
    from shared.auth.http import BearerAuthenticator, HttpxAuthentication
    provider = FakeTokenProvider()
    auth = HttpxAuthentication(BearerAuthenticator(provider, ["graph"]), "https://graph.microsoft.com",
                               explicit_auth_origins=["https://tenant.sharepoint.com"])
    requests = []
    async with httpx.AsyncClient(auth=auth, transport=httpx.MockTransport(
            lambda request: requests.append(request) or httpx.Response(200))) as client:
        await client.get("https://tenant.sharepoint.com/_api/test", headers={"Authorization": "Bearer sharepoint-token"})
    assert requests[0].headers["Authorization"] == "Bearer sharepoint-token"
    assert not provider.calls


@pytest.mark.asyncio
async def test_framework_uses_injected_auth_for_registration_heartbeat_and_jobs(monkeypatch, tmp_path):
    from connectors.framework.base_config import BaseConnectorConfig
    from connectors.framework.dsx_connector import DSXConnector
    from shared.models.connector_models import ScanRequestModel
    from shared.models.status_responses import StatusResponseEnum
    monkeypatch.setenv("DSXCONNECTOR_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DSXCONNECT_ENROLLMENT_TOKEN", "must-not-leak")
    auth = HeaderAuthenticator("Authorization", SecretSource.literal("chosen-credential"), prefix="Bearer ")
    connector = DSXConnector(BaseConnectorConfig(register_with_core=False, register_with_control_plane=True,
                                                dsx_connect_url="http://dsx.example"), control_plane_auth=auth)
    calls = []

    def handle(request):
        assert request.url.host == "dsx.example"
        assert request.headers["Authorization"] == "Bearer chosen-credential"
        assert "X-Enrollment-Token" not in request.headers
        calls.append(request)
        return httpx.Response(200, json={"integration_id": "int-one", "job_id": "job-one"})

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(transport=httpx.MockTransport(handle), **kwargs))
    assert (await connector.register_ng_control_plane()).status == StatusResponseEnum.SUCCESS
    assert (await connector.heartbeat_ng_control_plane()).status == StatusResponseEnum.SUCCESS
    item = ScanRequestModel(location="id", metainfo="file.txt")
    await connector._scan_file_request_ng(item)
    await connector._scan_file_request_batch_ng([item])
    assert len(calls) == 4


@pytest.mark.asyncio
async def test_framework_legacy_enrollment_header_is_preserved(monkeypatch, tmp_path):
    from connectors.framework.base_config import BaseConnectorConfig
    from connectors.framework.dsx_connector import DSXConnector
    monkeypatch.setenv("DSXCONNECTOR_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DSXCONNECT_ENROLLMENT_TOKEN", "legacy-token")
    connector = DSXConnector(BaseConnectorConfig(register_with_core=False))
    assert await connector._control_plane_auth.headers("POST", "http://dsx") == {"X-Enrollment-Token": "legacy-token"}
    connector._enrollment_token = "rotated-token"
    assert (await connector._control_plane_auth.headers("POST", "http://dsx"))["X-Enrollment-Token"] == "rotated-token"


def test_shared_settings_read_nested_env_for_both_consumers(monkeypatch):
    from connectors.sharepoint.config import SharepointConnectorConfig
    from connectors.onedrive.config import OneDriveConnectorConfig
    from connectors.framework.base_config import BaseConnectorConfig
    monkeypatch.setenv("DSXCONNECTOR_REPOSITORY_AUTH__METHOD", "workload_identity")
    monkeypatch.setenv("DSXCONNECTOR_REPOSITORY_AUTH__TENANT_ID", "tenant")
    monkeypatch.setenv("DSXCONNECTOR_REPOSITORY_AUTH__CLIENT_ID", "client")
    monkeypatch.setenv("DSXCONNECTOR_REPOSITORY_AUTH__FEDERATED_TOKEN__FILE", "/projected/token")
    for cls in (SharepointConnectorConfig, OneDriveConnectorConfig):
        config = cls()
        assert config.repository_auth.method == "workload_identity"
        assert config.repository_auth.federated_token.file == "/projected/token"
    monkeypatch.setenv("DSXCONNECTOR_CONTROL_PLANE_AUTH__METHOD", "header")
    monkeypatch.setenv("DSXCONNECTOR_CONTROL_PLANE_AUTH__HEADER_NAME", "X-Enrollment-Token")
    monkeypatch.setenv("DSXCONNECTOR_CONTROL_PLANE_AUTH__CREDENTIAL__FILE", "/secrets/enrollment")
    assert BaseConnectorConfig().control_plane_auth.credential.file == "/secrets/enrollment"


@pytest.mark.asyncio
async def test_inventory_uses_injected_identity_and_independent_cursor_key(monkeypatch, tmp_path):
    from connectors.onedrive.config import OneDriveConnectorConfig
    from connectors.onedrive.onedrive_client import OneDriveClient
    monkeypatch.setenv("DSXCONNECTOR_DATA_DIR", str(tmp_path))
    cfg = OneDriveConnectorConfig()
    cfg.user_id = "user"
    client = OneDriveClient(cfg, token_provider=FakeTokenProvider(), inventory_tenant_id="tenant")
    client._drive_id, client._drive_resource = "drive", "drives/drive"
    inventory = await client.inventory()
    assert inventory.tenant_id == "tenant"
    assert len(inventory.cursor_key) == 64
    assert (await client.inventory()).cursor_key == inventory.cursor_key
    assert not cfg.client_secret.get_secret_value()


@pytest.mark.asyncio
async def test_legacy_dsx_enrollment_exchange_is_cached_and_sanitized(monkeypatch):
    from shared.auth.dsx import DSXEnrollmentTokenProvider
    requests = []

    def handle(request):
        requests.append(request)
        assert request.headers["X-Enrollment-Token"] == "enrollment"
        return httpx.Response(200, json={"access_token": "access", "expires_in": 3600})

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(transport=httpx.MockTransport(handle), **kwargs))
    provider = DSXEnrollmentTokenProvider("https://dsx.example/token", SecretSource.literal("enrollment"))
    assert (await provider.get_token()).token == "access"
    assert (await provider.get_token()).token == "access"
    assert len(requests) == 1
    await provider.close()
    assert provider.peek() is None
