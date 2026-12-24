import asyncio
import threading

import httpx
import pytest

from dsx_connect_v2.app import create_app
from dsx_connect_v2.api.routes import ui
from dsx_connect_v2.api import scan_preparations
from dsx_connect_v2.config import settings
from dsx_connect_v2.control_plane.models import IntegrationCreate, ProtectedScopeCreate


def setup(monkeypatch):
    monkeypatch.setattr(settings,'control_plane_backend','memory')
    monkeypatch.setattr(settings,'job_bus_backend','memory')
    monkeypatch.setattr(scan_preparations,'preparations',scan_preparations.ScanPreparations())
    app=create_app(); cp=app.state.control_plane_service
    cp.create_integration(IntegrationCreate(integration_id='test',platform='gcs',platform_key='test',display_name='test'))
    cp.create_scope(ProtectedScopeCreate(scope_id='scope',integration_id='test',scope_type='path',resource_selector='bucket',display_name='test',mode='full_scan'))
    return app


async def status_until(client,state):
    async with asyncio.timeout(2):
        while True:
            response=await client.get('/api/v1/ui/scopes/scope/scan-start/request')
            if response.json()['state']==state:return response.json()
            await asyncio.sleep(0.01)


def test_start_returns_before_listing_and_exposes_progress_and_cancel(monkeypatch):
    app=setup(monkeypatch)
    entered=threading.Event()
    def listing(*args,**kwargs):
        kwargs['on_page'](3,42);entered.set()
        for _ in range(200):
            if kwargs['should_stop']():
                from fastapi import HTTPException
                raise HTTPException(409,'scan_preparation_cancelled')
            threading.Event().wait(0.01)
        pytest.fail('Cancellation was not observed')
    monkeypatch.setattr(ui,'_fetch_connector_object_listing',listing)
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
            response=await client.post('/api/v1/ui/scopes/scope/scan-start',json={'client_request_id':'request'})
            assert response.status_code==202
            assert await asyncio.to_thread(entered.wait,1)
            progress=(await client.get('/api/v1/ui/scopes/scope/scan-start/request')).json()
            assert progress['state']=='preparing' and progress['pages']==3 and progress['objects']==42
            assert (await client.get('/api/v1/health')).status_code==200
            duplicate=await client.post('/api/v1/ui/scopes/scope/scan-start',json={'client_request_id':'different'})
            assert duplicate.status_code==409
            cancel=await client.post('/api/v1/ui/scopes/scope/scan-start/request/cancel')
            assert cancel.json()['cancel_requested']
            await status_until(client,'cancelled')
            assert not app.state.job_service.list_jobs()
    asyncio.run(run())


def test_accepted_job_is_correlated_and_found_after_registry_reset(monkeypatch):
    app=setup(monkeypatch)
    monkeypatch.setattr(ui,'_fetch_connector_object_listing',lambda *a,**kw:([{'identity':'bucket/a.pdf','location':'a.pdf'}],True,1))
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
            assert (await client.post('/api/v1/ui/scopes/scope/scan-start',json={'client_request_id':'request'})).status_code==202
            accepted=await status_until(client,'accepted')
            assert accepted['job_id']
            monkeypatch.setattr(scan_preparations,'preparations',scan_preparations.ScanPreparations())
            recovered=(await client.get('/api/v1/ui/scopes/scope/scan-start/request')).json()
            assert recovered['job_id']==accepted['job_id']
            duplicate=(await client.post('/api/v1/ui/scopes/scope/scan-start',json={'client_request_id':'request'})).json()
            assert duplicate['job_id']==accepted['job_id']
            assert len(app.state.job_service.list_jobs())==1
    asyncio.run(run())


def test_unknown_preparation_reports_interrupted_without_retry(monkeypatch):
    app=setup(monkeypatch)
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
            response=await client.get('/api/v1/ui/scopes/scope/scan-start/request')
            assert response.json()['state']=='interrupted'
            assert not app.state.job_service.list_jobs()
    asyncio.run(run())
