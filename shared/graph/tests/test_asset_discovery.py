import importlib

import pytest

from shared.graph.drive_inventory import DriveInventory


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["sharepoint", "onedrive"])
async def test_connectors_share_inventory_but_keep_distinct_platforms(provider, monkeypatch):
    module = importlib.import_module(f"connectors.{provider}.{provider}_connector")
    assert module.connector.asset_discovery_handler is module.asset_discovery_handler
    assert module.connector.object_listing_handler is module.object_listing_handler
    assert module.connector._ng_platform() == provider
    client = module.sp_client if provider == "sharepoint" else module.client
    inv = DriveInventory(client, provider, "tenant", "drive", "Documents", "Test", "secret")

    async def inventory():
        return inv

    monkeypatch.setattr(client, "inventory", inventory)
    result = await module.asset_discovery_handler()
    assert result.assets[0].selector == f"{provider}://tenant/drive/Documents"
    assert not result.assets[0].metadata["access_verified"]
    legacy = await module.asset_discovery_handler(asset_type="bucket")
    assert legacy.status == "success" and legacy.asset_type == "folder"
    assert (await module.asset_discovery_handler(source="bad")).unsupported
    assert (await module.object_listing_handler(scope="outside")).message == "scope_outside_configured_root"

    async def failure():
        raise RuntimeError("secret-token")

    monkeypatch.setattr(client, "inventory", failure)
    for result in [await module.asset_discovery_handler(), await module.object_listing_handler()]:
        assert result.status == "error"
        assert "secret-token" not in result.model_dump_json()


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["sharepoint", "onedrive"])
async def test_client_factory_preserves_tenant_drive_and_filter(provider, monkeypatch):
    from pydantic import SecretStr
    if provider == "sharepoint":
        from connectors.sharepoint.config import SharepointConnectorConfig
        from connectors.sharepoint.sharepoint_client import SharePointClient
        config = SharepointConnectorConfig(
            sp_hostname="example.sharepoint.com", sp_site_path="Team", asset="https://example.sharepoint.com/sites/Team/Shared%20Documents/Files",
            filter="*.txt",
        )
        config.sp_tenant_id = "sp-tenant"
        config.sp_client_secret = SecretStr("sp-secret")
        client = SharePointClient(config)
        client._drive_id = "sp-drive"

        async def resolved():
            pass

        monkeypatch.setattr(client, "_ensure_site_and_drive", resolved)
        expected_root, expected_tenant = "Files", "sp-tenant"
    else:
        from connectors.onedrive.config import OneDriveConnectorConfig
        from connectors.onedrive.onedrive_client import OneDriveClient
        config = OneDriveConnectorConfig(asset="/Files", filter="*.txt")
        config.tenant_id = "od-tenant"
        config.user_id = "selected-user"
        config.client_secret = SecretStr("od-secret")
        client = OneDriveClient(config)
        client._drive_id = "od-drive"

        async def resolved():
            pass

        monkeypatch.setattr(client, "_ensure_drive", resolved)
        expected_root, expected_tenant = "Files", "od-tenant"
    inventory = await client.inventory()
    assert inventory.tenant_id == expected_tenant
    assert inventory.root == expected_root
    assert inventory.file_filter == "*.txt"
    assert inventory.provider == provider
    assert inventory.selector("Files").startswith(f"{provider}://{expected_tenant}/")
