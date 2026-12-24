from types import SimpleNamespace
import httpx
import pytest

from shared.graph.drive_inventory import DriveInventory, InventoryInputError, inventory_error


class FakeGraph:
    def __init__(self, handler):
        self.requests = []
        self.session = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    def graph_url(self, path):
        return "https://graph.microsoft.com/v1.0/" + path

    async def auth_headers(self):
        return {"Authorization": "Bearer test-token"}

    async def get_client(self):
        return self.session


@pytest.fixture
def inventory():
    def handler(request):
        seen.append(str(request.url))
        path = request.url.path
        if path.endswith("root:/base:"):
            return httpx.Response(200, json={"id": "base", "folder": {}})
        if path.endswith("root:/base:/children"):
            if "$skiptoken" not in request.url.params:
                return httpx.Response(200, json={"value": [
                    {"id": "folder", "name": "Team #1", "folder": {}},
                    {"id": "shortcut", "name": "Outside", "folder": {}, "remoteItem": {"id": "external"}},
                    {"id": "a", "name": "a.txt", "file": {}, "size": 12},
                ], "@odata.nextLink": str(request.url) + "&$skiptoken=page2"})
            return httpx.Response(200, json={"value": [
                {"id": "folder2", "name": "Legal", "folder": {}},
                {"id": "old", "name": "deleted.txt", "file": {}, "deleted": {}},
                {"id": "b", "name": "b.tmp", "file": {}},
            ]})
        if path.endswith("root:/base/Team #1:/children"):
            return httpx.Response(200, json={"value": [{"id": "nested", "name": "nested.txt", "file": {}, "size": 3}]})
        if path.endswith("root:/base/Legal:/children"):
            return httpx.Response(200, json={"value": []})
        return httpx.Response(404)

    seen = []
    client = FakeGraph(handler)
    inv = DriveInventory(client, "onedrive", "tenant", "drive", "base", "user@example.com", "test-secret")
    inv.seen = seen
    return inv


async def all_pages(fetch):
    items, cursor = [], None
    for _ in range(30):
        page = await fetch(cursor)
        items.extend(page.assets if hasattr(page, "assets") else page.objects)
        cursor = page.next_cursor
        if not cursor:
            return items
    pytest.fail("cursor did not terminate")


@pytest.mark.asyncio
async def test_discovery_pages_root_and_folders_without_shortcuts(inventory):
    items = await all_pages(lambda cursor: inventory.discover(limit=1, cursor=cursor))
    assert [item.selector for item in items] == [
        "onedrive://tenant/drive/base", "onedrive://tenant/drive/base/Team%20%231",
        "onedrive://tenant/drive/base/Legal",
    ]
    assert all(item.metadata["access_verified"] for item in items)
    assert items[0].metadata["configured_root"]
    assert len({item.id for item in items}) == 3


@pytest.mark.asyncio
async def test_recursive_object_pages_return_readable_ids_and_apply_filter(inventory):
    inventory.file_filter = "*.txt"
    items = await all_pages(lambda cursor: inventory.objects(scope=inventory.selector("base"), limit=1, cursor=cursor))
    assert [item.location for item in items] == ["nested", "a"]
    assert [item.size_in_bytes for item in items] == [3, 12]
    assert "Team%20%231" in items[0].identity
    assert all(item.metadata["drive_id"] == "drive" for item in items)


@pytest.mark.asyncio
async def test_empty_filtered_pages_keep_continuation(inventory):
    inventory.max_requests = 1
    items = await all_pages(lambda cursor: inventory.discover(source="inventory_enumeration", limit=1, cursor=cursor,
                                                              mode="contains", needle="Legal"))
    assert len(items) == 1 and items[0].display_name.endswith("Legal")


@pytest.mark.asyncio
async def test_continuation_is_bound_to_scope_tenant_filter_and_operation(inventory):
    first = await inventory.discover(limit=1)
    for call in [
        lambda: inventory.objects(cursor=first.next_cursor),
        lambda: inventory.discover(limit=1, cursor=first.next_cursor, needle="changed"),
        lambda: inventory.discover(limit=1, cursor=first.next_cursor[:-8] + "aaaaaaaa"),
    ]:
        with pytest.raises(InventoryInputError, match="invalid_cursor"):
            await call()
    inventory.tenant_id = "another-tenant"
    with pytest.raises(InventoryInputError, match="invalid_cursor"):
        await inventory.discover(cursor=first.next_cursor)


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", ["other", "base-other", "base/../other", "onedrive://tenant/another/base", "sharepoint://tenant/drive/base"])
async def test_scope_cannot_escape_configured_boundary(inventory, scope):
    with pytest.raises(InventoryInputError):
        await inventory.objects(scope=scope)
    assert not inventory.seen


@pytest.mark.asyncio
async def test_untrusted_graph_continuation_does_not_receive_credentials(inventory):
    def handler(request):
        return httpx.Response(200, json={"value": [], "@odata.nextLink": "https://attacker.example/steal"})
    inventory.client.session = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    with pytest.raises(InventoryInputError, match="invalid_graph_continuation"):
        await inventory.objects()


@pytest.mark.asyncio
async def test_configured_scope_is_not_claimed_as_verified(inventory):
    page = await inventory.discover(source="configured_asset")
    assert not page.assets[0].metadata["access_verified"]
    assert not inventory.seen


def test_error_messages_do_not_leak_graph_body_or_credentials():
    response = httpx.Response(403, request=httpx.Request("GET", "https://graph.microsoft.com"), text="SECRET")
    assert inventory_error(httpx.HTTPStatusError("SECRET", request=response.request, response=response)) == ("permission_denied", "graph_access_denied")
    assert inventory_error(RuntimeError("SECRET")) == ("error", "graph_inventory_failed")


@pytest.mark.parametrize("drive_path", ["b!example", "b%21example", "b%21exampl%65"])
def test_graph_continuation_accepts_equivalent_drive_encoding(drive_path):
    client = SimpleNamespace(graph_url=lambda path: "https://graph.microsoft.com/v1.0/" + path)
    inv = DriveInventory(client, "sharepoint", "tenant", "b!example", "", "Test", "key")
    inv.validate_url(f"https://graph.microsoft.com/v1.0/drives/{drive_path}/root/delta?token=test")


@pytest.mark.parametrize("url", [
    "https://attacker.example/v1.0/drives/b!example/root/delta",
    "https://graph.microsoft.com/v1.0/drives/b!other/root/delta",
    "https://graph.microsoft.com/v1.0/drives/b!example-other/root/delta",
    "https://graph.microsoft.com/v1.0/drives/b!example/root/%2e%2e/delta",
    "https://graph.microsoft.com/v1.0/drives/b!example%2froot/delta",
    "https://graph.microsoft.com/v1.0/drives/b!example/root/delta#fragment",
])
def test_graph_continuation_keeps_origin_and_drive_boundary(url):
    client = SimpleNamespace(graph_url=lambda path: "https://graph.microsoft.com/v1.0/" + path)
    inv = DriveInventory(client, "sharepoint", "tenant", "b!example", "", "Test", "key")
    with pytest.raises(InventoryInputError, match="invalid_graph_continuation"):
        inv.validate_url(url)


@pytest.mark.asyncio
async def test_request_filter_is_scope_relative_and_prunes_provider_walk(inventory):
    policy = {'protection_filter': '+ */\n+ *.txt\n- *'}
    items = await all_pages(lambda cursor: inventory.objects(
        scope='base', limit=1, cursor=cursor, protection_policy=policy,
        restriction='- /Legal/***'))
    assert [x.display_name for x in items] == ['base/Team #1/nested.txt', 'base/a.txt']
    assert not any('Legal' in url for url in inventory.seen)


@pytest.mark.asyncio
async def test_filtered_cursor_cannot_be_reused_with_changed_selection(inventory):
    policy = {'protection_filter': '+ */\n+ *.txt\n- *'}
    first = await inventory.objects(limit=1, protection_policy=policy)
    assert first.next_cursor and first.selection_applied
    for kwargs in [dict(protection_policy={'protection_filter': ''}),
                   dict(protection_policy=policy, restriction='- *.tmp')]:
        with pytest.raises(InventoryInputError, match='invalid_cursor'):
            await inventory.objects(limit=1, cursor=first.next_cursor, **kwargs)


@pytest.mark.asyncio
async def test_excluded_page_preserves_continuation_and_matched_limit(inventory):
    inventory.max_requests = 1
    first = await inventory.objects(limit=1, protection_policy={'protection_filter': '- **'})
    assert first.objects == []
    assert first.next_cursor
    # A resumed page can still be empty and must eventually terminate.
    items = await all_pages(lambda cursor: inventory.objects(
        limit=1, cursor=cursor, protection_policy={'protection_filter': '- **'}))
    assert items == []


@pytest.mark.asyncio
async def test_request_rules_are_relative_to_nested_scope_not_configured_root(inventory):
    page = await inventory.objects(scope='base/Team #1',
        protection_policy={'protection_filter': '+ /nested.txt\n- *'})
    assert [x.display_name for x in page.objects] == ['base/Team #1/nested.txt']
