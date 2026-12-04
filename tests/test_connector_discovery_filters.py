"""Exercise each adapter's registered mapping, not only the shared matcher."""
import importlib
import pytest

from shared.graph.drive_inventory import DriveInventory


@pytest.mark.asyncio
@pytest.mark.parametrize('name', ['aws_s3','azure_blob_storage','google_cloud_storage','filesystem','jira','sharepoint','onedrive'])
async def test_deployment_filter_hides_configured_asset_and_is_not_table_search(name, monkeypatch, tmp_path):
    filenames = {'aws_s3':'aws_s3_connector','azure_blob_storage':'azure_blob_storage_connector',
                 'google_cloud_storage':'google_cloud_storage_connector'}
    module = importlib.import_module('connectors.'+name+'.'+filenames.get(name,name+'_connector'))
    monkeypatch.setattr(module.config,'asset',str(tmp_path) if name == 'filesystem' else 'example')
    if name == 'jira':
        monkeypatch.setattr(module.config,'jira_demo_mode',False)
        monkeypatch.setattr(module.config,'jira_discover_spaces',False)
    if name in {'sharepoint','onedrive'}:
        client = module.sp_client if name == 'sharepoint' else module.client
        async def inventory():
            return DriveInventory(client,name,'tenant','drive','','User','key',discovery_base='sites/Team/Documents' if name == 'sharepoint' else 'users/user-id')
        monkeypatch.setattr(client,'inventory',inventory)
    monkeypatch.setattr(module.config,'discovery_filter','')
    visible = await module.connector.asset_discovery_handler(source='configured_asset')
    assert visible.assets and visible.status == 'success'
    monkeypatch.setattr(module.config,'discovery_filter','- /***')
    hidden = await module.connector.asset_discovery_handler(source='configured_asset')
    assert hidden.assets == [] and hidden.status == 'success'
    # A request-supplied table search cannot override deployment exclusions.
    hidden = await module.connector.asset_discovery_handler(source='configured_asset',asset_filter_mode='contains',asset_filter_value='example')
    assert not hidden.assets
