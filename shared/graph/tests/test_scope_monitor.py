from types import SimpleNamespace

import pytest

from shared.graph.scope_monitor import SharePointScopeMonitor
from shared.graph.drive_inventory import DriveInventory, InventoryInputError


@pytest.mark.asyncio
async def test_monitor_only_queues_enabled_scopes_and_commits_after_acceptance(tmp_path):
    calls, batches = [], []
    enabled = [True]
    success = [False]
    base = 'https://graph.microsoft.com/v1.0/drives/drive/root/delta'

    class Client:
        tenant_inventory_enabled = True

        def graph_url(self, path):
            return 'https://graph.microsoft.com/v1.0/' + path

        async def inventory(self, scope=None):
            return inv

    client = Client()
    inv = DriveInventory(client,'sharepoint','tenant','drive','','Test','key')

    async def get(url):
        calls.append(url)
        if 'token=latest' in url:
            return {'value':[], '@odata.deltaLink':base+'?token=one'}
        return {'value':[
            {'id':'yes','name':'file.txt','file':{},'size':4,'parentReference':{'driveId':'drive','path':'/drives/drive/root:/selected'}},
            {'id':'no','name':'outside.txt','file':{},'parentReference':{'path':'/drives/drive/root:/other'}},
            {'id':'gone','name':'deleted.txt','file':{},'deleted':{},'parentReference':{'path':'/drives/drive/root:/selected'}},
        ],'@odata.deltaLink':base+'?token=two'}

    inv.get = get

    async def scopes():
        return [{'scope_id':'scope','enabled':enabled[0],'mode':'monitor','resource_selector':inv.selector('selected')}]

    async def enqueue(requests):
        batches.append(requests)
        return SimpleNamespace(status='success' if success[0] else 'error')

    monitor = SharePointScopeMonitor(lambda:client,scopes,enqueue,tmp_path)
    await monitor.poll_once()
    assert not batches  # Initial baseline is not a historical full scan.
    checkpoint = monitor.path('tenant','drive')
    assert 'token=one' in checkpoint.read_text()
    with pytest.raises(InventoryInputError,match='enqueue_failed'):
        await monitor.poll_once()
    assert 'token=one' in checkpoint.read_text()
    success[0] = True
    assert await monitor.poll_once() == 1
    assert 'token=two' in checkpoint.read_text()
    assert batches[-1][0].metainfo == 'sharepoint://tenant/drive/selected/file.txt'
    assert batches[-1][0].location == 'spitem://tenant/drive/yes'
    enabled[0] = False
    before = len(calls)
    assert await monitor.poll_once() == 0
    assert len(calls) == before


@pytest.mark.asyncio
async def test_missing_parent_path_does_not_advance_checkpoint(tmp_path):
    inv = DriveInventory(None, 'sharepoint', 'tenant', 'drive', '', 'Test', 'key')
    async def get(url):
        return {'value': [{'id': 'changed', 'name': 'file.txt', 'file': {}}],
                '@odata.deltaLink': 'https://graph.microsoft.com/v1.0/drives/drive/root/delta?token=new'}
    inv.get = get
    async def inventory(scope=None):
        return inv
    async def scopes():
        return [{'scope_id': 'scope', 'enabled': True, 'mode': 'monitor',
                 'resource_selector': inv.selector('selected')}]
    async def enqueue(requests):
        pytest.fail('An unresolved file must not be queued')
    monitor = SharePointScopeMonitor(lambda: SimpleNamespace(inventory=inventory), scopes, enqueue, tmp_path)
    checkpoint = monitor.path('tenant', 'drive')
    monitor.save(checkpoint, 'https://graph.microsoft.com/v1.0/drives/drive/root/delta?token=old')
    with pytest.raises(InventoryInputError, match='parent_path_missing'):
        await monitor.poll_once()
    assert 'token=old' in checkpoint.read_text()
