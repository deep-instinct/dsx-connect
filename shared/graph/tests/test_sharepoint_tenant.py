from types import SimpleNamespace
from urllib.parse import unquote

import httpx
import pytest

from shared.graph.sharepoint_inventory import SharePointInventory
from shared.graph.drive_inventory import InventoryInputError


class Graph:
    tenant_inventory_enabled = True

    def __init__(self, handler):
        self.urls = []
        def record(request):
            self.urls.append(str(request.url))
            return handler(request)
        self.session = httpx.AsyncClient(transport=httpx.MockTransport(record))

    def graph_url(self, path):
        return 'https://graph.microsoft.com/v1.0/' + path

    async def get_client(self):
        return self.session

    async def auth_headers(self):
        return {}


def graph_handler(request):
    path = unquote(request.url.path)
    if path.endswith('/sites'):
        return httpx.Response(200, json={'value':[{'id':'site1','displayName':'Team','webUrl':'https://example.sharepoint.com/sites/Team'}],
                                        '@odata.nextLink':'https://graph.microsoft.com/v1.0/sites?page=2'} if 'page' not in request.url.params else {'value':[]})
    if path.endswith('/sites/example.sharepoint.com:/sites/Team'):
        return httpx.Response(200, json={'id':'site1','displayName':'Team','webUrl':'https://example.sharepoint.com/sites/Team'})
    if path.endswith('/sites/site1/drives'):
        return httpx.Response(200, json={'value':[{'id':'drive1','name':'Documents','driveType':'documentLibrary'},
                                                 {'id':'drive2','name':'Archive','driveType':'documentLibrary'}]})
    if path.endswith('/sites/site1'):
        return httpx.Response(200, json={'id':'site1','displayName':'Team','webUrl':'https://example.sharepoint.com/sites/Team'})
    if path.endswith('/drives/drive1/list') or path.endswith('/drives/drive2/list'):
        return httpx.Response(200, json={'parentReference':{'siteId':'site1'}})
    if path.endswith('/drives/drive1') or path.endswith('/drives/drive2'):
        return httpx.Response(200, json={'name':'Archive' if path.endswith('/drive2') else 'Documents','driveType':'documentLibrary'})
    if path.endswith('/drive1/root/children'):
        return httpx.Response(200, json={'value':[{'id':'folder','name':'Nested','folder':{}}]})
    if path.endswith('/drive1/root:/Nested:/children'):
        return httpx.Response(200, json={'value':[{'id':'deep','name':'Deep','folder':{}},
                                                 {'id':'file1','name':'sample.txt','file':{},'size':10}]})
    if path.endswith('/drive1/root:/Nested/Deep:/children') or path.endswith('/drive2/root/children'):
        return httpx.Response(200, json={'value':[]})
    return httpx.Response(404)


async def collect(inv, **kwargs):
    output, cursor = [], None
    for _ in range(40):
        page = await inv.discover(limit=1, cursor=cursor, **kwargs)
        output.extend(page.assets)
        cursor = page.next_cursor
        if not cursor:
            return output
    pytest.fail('inventory did not complete')


@pytest.mark.asyncio
async def test_tenant_pages_include_libraries_and_nested_folders(tmp_path):
    graph = Graph(graph_handler)
    inv = SharePointInventory(graph,tenant_id='tenant',hostname='example.sharepoint.com',cursor_key='key',include_folders=True)
    assets = await collect(inv)
    assert [asset.display_name for asset in assets] == ['Team / Documents','Team / Documents / Nested',
                                                       'Team / Documents / Nested/Deep','Team / Archive']
    assert len({asset.selector for asset in assets}) == 4
    assert all(url.startswith('https://graph.microsoft.com/') for url in graph.urls)


@pytest.mark.asyncio
async def test_selected_site_never_calls_tenant_search():
    graph = Graph(graph_handler)
    inv = SharePointInventory(graph,tenant_id='tenant',hostname='example.sharepoint.com',cursor_key='key',
                              sites=['https://example.sharepoint.com/sites/Team'],include_folders=True)
    assets = await collect(inv)
    assert len(assets) == 4
    assert all('search=' not in url for url in graph.urls)
    scoped = await inv.resolve_drive(assets[1].selector)
    objects, cursor = [], None
    for _ in range(10):
        page = await scoped.objects(scope=assets[1].selector, cursor=cursor)
        objects += page.objects
        cursor = page.next_cursor
        if not cursor:
            break
    assert [item.location for item in objects] == ['spitem://tenant/drive1/file1']


@pytest.mark.asyncio
async def test_cursor_cannot_be_reused_under_other_site_boundary():
    graph = Graph(graph_handler)
    inv = SharePointInventory(graph,tenant_id='tenant',hostname='example.sharepoint.com',cursor_key='key')
    page = await inv.discover(limit=1)
    other = SharePointInventory(graph,tenant_id='tenant',hostname='other.sharepoint.com',cursor_key='key')
    with pytest.raises(InventoryInputError,match='invalid_cursor'):
        await other.discover(cursor=page.next_cursor)


@pytest.mark.asyncio
async def test_drive_outside_selected_site_is_rejected():
    graph = Graph(graph_handler)
    inv = SharePointInventory(graph,tenant_id='tenant',hostname='example.sharepoint.com',cursor_key='key',
                              sites=['https://example.sharepoint.com/sites/Other'])
    with pytest.raises(InventoryInputError,match='outside_discovery_sites'):
        await inv.resolve_drive('sharepoint://tenant/drive1/')
    with pytest.raises(InventoryInputError,match='not_served'):
        await inv.resolve_drive('sharepoint://other-tenant/drive1/')


@pytest.mark.asyncio
async def test_permission_failure_is_not_reported_as_empty_complete_inventory():
    graph = Graph(lambda request:httpx.Response(403))
    inv = SharePointInventory(graph,tenant_id='tenant',hostname='example.sharepoint.com',cursor_key='key')
    with pytest.raises(httpx.HTTPStatusError):
        await inv.discover()


@pytest.mark.asyncio
async def test_default_inventory_lists_library_roots_without_walking_folders():
    graph = Graph(graph_handler)
    inv = SharePointInventory(graph,tenant_id='tenant',hostname='example.sharepoint.com',cursor_key='key')
    assets = await collect(inv)
    assert [asset.display_name for asset in assets] == ['Team / Documents', 'Team / Archive']
    assert all(asset.metadata['kind'] == 'document_library' for asset in assets)
    assert all('/children' not in url for url in graph.urls)
    # Existing library scope identity and recursive file enumeration are retained.
    assert assets[0].selector == 'sharepoint://tenant/drive1/'
    scoped = await inv.resolve_drive(assets[0].selector)
    objects, cursor = [], None
    for _ in range(10):
        page = await scoped.objects(scope=assets[0].selector, cursor=cursor)
        objects.extend(page.objects)
        cursor = page.next_cursor
        if not cursor:
            break
    assert [item.location for item in objects] == ['spitem://tenant/drive1/file1']


@pytest.mark.asyncio
async def test_excluded_site_is_pruned_before_library_listing():
    graph = Graph(graph_handler)
    inv = SharePointInventory(graph,tenant_id='tenant',hostname='example.sharepoint.com',cursor_key='key',
                              discovery_filter='- /sites/Team/***')
    assert await collect(inv) == []
    assert not any('/drives' in url or '/children' in url for url in graph.urls)
    # Discovery selection does not revoke repository access or existing scopes.
    assert (await inv.resolve_drive('sharepoint://tenant/drive1/')).drive_id == 'drive1'


@pytest.mark.asyncio
async def test_site_allowlist_and_library_exclusion_use_url_path_not_label():
    graph = Graph(graph_handler)
    inv = SharePointInventory(graph,tenant_id='tenant',hostname='example.sharepoint.com',cursor_key='key',
                              discovery_filter='- /sites/Team/Archive/***\n+ /sites/\n+ /sites/Team/***\n- /***')
    assets = await collect(inv)
    assert [asset.display_name for asset in assets] == ['Team / Documents']
    assert assets[0].metadata['discovery_path'] == 'sites/Team/Documents'
    assert (await inv.resolve_drive('sharepoint://tenant/drive2/')).drive_id == 'drive2'


@pytest.mark.asyncio
async def test_rule_changes_invalidate_sharepoint_discovery_cursor():
    graph = Graph(graph_handler)
    inv = SharePointInventory(graph,tenant_id='tenant',hostname='example.sharepoint.com',cursor_key='key')
    page = await inv.discover(limit=1)
    filtered = SharePointInventory(graph,tenant_id='tenant',hostname='example.sharepoint.com',cursor_key='key',
                                   discovery_filter='- /sites/Team/Archive/***')
    with pytest.raises(InventoryInputError,match='invalid_cursor'):
        await filtered.discover(cursor=page.next_cursor)
