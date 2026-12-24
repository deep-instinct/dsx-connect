"""Slow repository I/O must not starve the API health endpoint."""
import asyncio
import threading

import httpx
import pytest

from dsx_connect_v2.app import create_app
from dsx_connect_v2.api.routes import ui
from dsx_connect_v2.control_plane.models import IntegrationCreate, ProtectedScopeCreate


@pytest.mark.parametrize('operation',['enumeration','preview','discovery'])
def test_health_remains_responsive_during_connector_io(monkeypatch,operation):
    from dsx_connect_v2.config import settings
    monkeypatch.setattr(settings,"control_plane_backend","memory")
    monkeypatch.setattr(settings,"job_bus_backend","memory")
    app = create_app()
    cp = app.state.control_plane_service
    cp.create_integration(IntegrationCreate(integration_id='test',platform='gcs',platform_key='test',display_name='test'))
    cp.create_scope(ProtectedScopeCreate(scope_id='scope',integration_id='test',scope_type='path',resource_selector='bucket',
                                        display_name='test',mode='full_scan'))
    started,release,finished = threading.Event(),threading.Event(),threading.Event()
    def slow(*args,**kwargs):
        started.set()
        try:
            assert release.wait(3), 'Repository call was not released; event loop may be blocked'
            if operation=='discovery':
                return {'asset_type':'bucket','assets':[{'id':'bucket','selector':'bucket'}]}
            if operation=='preview':
                return ['bucket/a.pdf']
            return [{'identity':'bucket/a.pdf','location':'a.pdf'}],True,1
        finally:
            finished.set()
    if operation=='preview':
        monkeypatch.setattr(ui,'_fetch_connector_object_listing',lambda *a,**kw:([],False,0))
        monkeypatch.setattr(ui,'_fetch_connector_preview',slow)
    elif operation=='enumeration':
        monkeypatch.setattr(ui,'_fetch_connector_object_listing',slow)
    else:
        monkeypatch.setattr(ui,'_fetch_connector_assets',slow)
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
            request = client.get('/api/v1/ui/integrations/test/assets') if operation=='discovery' else client.post('/api/v1/ui/scopes/scope/scan',json={'limit':1})
            pending = asyncio.create_task(request)
            try:
                assert await asyncio.to_thread(started.wait,1)
                health = await asyncio.wait_for(client.get('/api/v1/health'),timeout=0.5)
                assert health.status_code == 200
                assert not finished.is_set(), 'Health only responded after slow I/O completed'
            finally:
                release.set()
                response = await pending
            assert response.status_code == 200
    asyncio.run(run())
