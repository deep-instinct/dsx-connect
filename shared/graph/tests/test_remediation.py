from types import SimpleNamespace
import httpx
import pytest
from shared.graph.remediation import move_protected_item
from shared.graph.drive_inventory import DriveInventory, InventoryInputError


@pytest.mark.asyncio
async def test_quarantine_creates_folder_and_moves_same_drive_without_overwrite():
    writes = []
    def handler(request):
        path = request.url.path
        if request.method == 'PATCH':
            import json
            writes.append(json.loads(request.content))
            assert request.headers['If-Match'] == 'version1'
            return httpx.Response(200, json={'id':'file','name':'probe.pdf_suffix'})
        if request.method == 'POST':
            return httpx.Response(201, json={'id':'quarantine','folder':{}})
        if path.endswith('/items/file') or path.endswith('root:/dsx-connect/probe.pdf:'):
            return httpx.Response(200,json={'id':'file','name':'probe.pdf','eTag':'version1','file':{},'parentReference':{'path':'/drives/drive/root:/dsx-connect'}})
        if path.endswith('root:/di-quarantine:'):
            return httpx.Response(404,json={})
        return httpx.Response(200,json={'id':'root','folder':{}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as session:
        class Client:
            def graph_url(self,path):return 'https://graph.microsoft.com/v1.0/'+path
            async def get_client(self):return session
            async def auth_headers(self):return {}
            async def inventory(self,root):return DriveInventory(self,'sharepoint','tenant','drive','','Documents','secret')
        c=Client()
        x=await move_protected_item(c,'tenant','spitem://tenant/drive/file','sharepoint://tenant/drive/', 'di-quarantine','probe.pdf_suffix')
        assert x['id']=='file'
        assert writes==[{'parentReference':{'id':'quarantine'},'name':'probe.pdf_suffix','@microsoft.graph.conflictBehavior':'fail'}]
        await move_protected_item(c,'tenant','sharepoint://tenant/drive/dsx-connect/probe.pdf','sharepoint://tenant/drive/', 'di-quarantine','probe.pdf_suffix')
        assert len(writes) == 2
        with pytest.raises(InventoryInputError,match='drive_mismatch'):
            await move_protected_item(c,'tenant','spitem://tenant/other/file','sharepoint://tenant/drive/', 'di-quarantine','probe.pdf_suffix')
        with pytest.raises(InventoryInputError,match='outside_protected_root'):
            await move_protected_item(c,'tenant','spitem://tenant/drive/file','sharepoint://tenant/drive/dsx-connect','elsewhere','probe.pdf_suffix')
