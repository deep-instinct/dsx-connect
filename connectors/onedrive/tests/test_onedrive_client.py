import asyncio
import sys
import types
from unittest.mock import patch

import httpx
import pytest

from connectors.onedrive.config import OneDriveConnectorConfig
from connectors.onedrive.onedrive_client import OneDriveClient
from shared.graph.base import MSGraphClientBase

GRAPH_BASE = MSGraphClientBase.GRAPH_BASE


def _response(status_code, url, **kwargs):
    return httpx.Response(status_code, request=httpx.Request("GET", url), **kwargs)


def _cfg(**overrides):
    # NB: pass values via validation aliases; when DSXCONNECTOR_ONEDRIVE_* env vars are
    # present (e.g. .dev.env auto-loaded at import), pydantic-settings rejects field-name
    # kwargs for aliased fields.
    base = dict(
        DSXCONNECTOR_ONEDRIVE_TENANT_ID="tenant",
        DSXCONNECTOR_ONEDRIVE_CLIENT_ID="client",
        DSXCONNECTOR_ONEDRIVE_CLIENT_SECRET="secret",
        DSXCONNECTOR_ONEDRIVE_USER_ID="user@contoso.com",
    )
    base.update(overrides)
    return OneDriveConnectorConfig(**base)


class _DummyMSAL:
    def __init__(self, *args, **kwargs):
        pass

    def acquire_token_for_client(self, scopes=None):
        return {"access_token": "tok", "expires_in": 3600}


def _stub_msal(monkeypatch):
    monkeypatch.setitem(sys.modules, "msal", types.SimpleNamespace(ConfidentialClientApplication=_DummyMSAL))


@pytest.mark.asyncio
async def test_token_acquisition_and_list(monkeypatch):
    client = OneDriveClient(_cfg())
    _stub_msal(monkeypatch)

    async def fake_get(self, url, headers=None, follow_redirects=False):
        if url == f"{GRAPH_BASE}/users/user@contoso.com/drive":
            return _response(200, url, json={"id": "drive-id"})
        if url.startswith(f"{GRAPH_BASE}/users/user@contoso.com/drive/root/children"):
            return _response(200, url, json={"value": [{"id": "1", "name": "a.txt"}]})
        return _response(404, url)

    with patch.object(httpx.AsyncClient, "get", new=fake_get):
        items = await client.list_files("")
        assert items and items[0]["name"] == "a.txt"


@pytest.mark.asyncio
async def test_download_by_id(monkeypatch):
    client = OneDriveClient(_cfg())
    _stub_msal(monkeypatch)

    async def fake_get(self, url, headers=None, follow_redirects=False):
        if url == f"{GRAPH_BASE}/users/user@contoso.com/drive":
            return _response(200, url, json={"id": "drive-id"})
        if url == f"{GRAPH_BASE}/users/user@contoso.com/drive/items/abc/content":
            return _response(200, url, content=b"hello")
        return _response(404, url)

    with patch.object(httpx.AsyncClient, "get", new=fake_get):
        resp = await client.download_file("abc")
        assert resp.status_code == 200
        assert resp.content == b"hello"


@pytest.mark.asyncio
async def test_download_by_path(monkeypatch):
    client = OneDriveClient(_cfg())
    _stub_msal(monkeypatch)

    async def fake_get(self, url, headers=None, follow_redirects=False):
        if url == f"{GRAPH_BASE}/users/user@contoso.com/drive":
            return _response(200, url, json={"id": "drive-id"})
        if url == f"{GRAPH_BASE}/users/user@contoso.com/drive/root:/docs/a.txt:/content":
            return _response(200, url, content=b"by-path")
        return _response(404, url)

    with patch.object(httpx.AsyncClient, "get", new=fake_get):
        resp = await client.download_file("docs/a.txt")
        assert resp.status_code == 200
        assert resp.content == b"by-path"


@pytest.mark.asyncio
async def test_move_creates_folders_and_patches(monkeypatch):
    client = OneDriveClient(_cfg())
    _stub_msal(monkeypatch)

    calls = {"post": [], "get": [], "patch": []}

    async def fake_get(self, url, headers=None, follow_redirects=False):
        calls["get"].append(url)
        if url == f"{GRAPH_BASE}/users/user@contoso.com/drive":
            return _response(200, url, json={"id": "drive-id"})
        # Folder probes 404 so ensure_folder creates them
        if "/root:/" in url:
            return _response(404, url)
        return _response(404, url)

    async def fake_post(self, url, headers=None, json=None, content=None):
        calls["post"].append((url, json))
        return httpx.Response(200, request=httpx.Request("POST", url), json={"id": "folder-created"})

    async def fake_patch(self, url, headers=None, json=None):
        calls["patch"].append((url, json))
        return httpx.Response(200, request=httpx.Request("PATCH", url), json={"id": "moved-id"})

    with patch.object(httpx.AsyncClient, "get", new=fake_get), \
         patch.object(httpx.AsyncClient, "post", new=fake_post), \
         patch.object(httpx.AsyncClient, "patch", new=fake_patch):
        res = await client.move_file("item123", "quarantine/sub")
        assert res["id"] == "moved-id"
        assert any("/children" in u for u, _ in calls["post"])  # folders created
        assert len(calls["patch"]) == 1


@pytest.mark.asyncio
async def test_graph_token_returns_access_token(monkeypatch):
    client = OneDriveClient(_cfg())
    _stub_msal(monkeypatch)
    token = await client.graph_token()
    assert token == "tok"


@pytest.mark.asyncio
async def test_ensure_drive_requires_user_id():
    client = OneDriveClient(_cfg(DSXCONNECTOR_ONEDRIVE_USER_ID=""))
    with pytest.raises(RuntimeError, match="user_id is required"):
        await client._ensure_drive()
