import asyncio
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from dsx_connect_v2.app import create_app
from dsx_connect_v2.control_plane.models import IntegrationCreate, ProtectedScopeCreate
from dsx_connect_v2.control_plane.repository import InMemoryControlPlaneRepository
from dsx_connect_v2.control_plane.service import ControlPlaneService
from dsx_connect_v2.jobs.bus import InMemoryJobBus
from dsx_connect_v2.jobs.models import BatchJobSubmitRequest
from dsx_connect_v2.jobs.repository import InMemoryJobRepository
from dsx_connect_v2.jobs.service import JobService


def setup_service():
    cp = ControlPlaneService(InMemoryControlPlaneRepository())
    cp.create_integration(IntegrationCreate(integration_id='gcs',platform='gcs',platform_key='test',display_name='test'))
    cp.create_scope(ProtectedScopeCreate(scope_id='scope',integration_id='gcs',scope_type='path',resource_selector='bucket',
        display_name='bucket',mode='monitor',post_scan_policy={'protection_filter':'+ */\n+ *.pdf\n- *',
        'non_compliance':{'quarantine_target':{'path':'hold'}}}))
    bus = InMemoryJobBus()
    return JobService(InMemoryJobRepository(),bus,control_plane=cp),bus


@pytest.mark.parametrize('source',['connector_monitor','ui_scope_scan','scheduled_scope_scan'])
def test_all_scan_sources_apply_same_profile_filter(source):
    service,bus = setup_service()
    payload = BatchJobSubmitRequest(integration_id='gcs',scope_id=None if source=='connector_monitor' else 'scope',
        payload={'source':source},items=[{'object_identity':'bucket/'+path,'payload':{'path':path}}
        for path in ['sub/a.pdf','sub/a.txt','hold/a.pdf']])
    result = asyncio.run(service.submit_batch_job(payload))
    assert result.item_summary.total == 1
    assert result.job.payload['filterExcludedCount'] == 2
    assert service.repo.list_job_items(job_id=result.job.job_id)[0].object_identity == 'bucket/sub/a.pdf'


def test_all_excluded_is_success_without_scan_publication():
    service,bus = setup_service()
    result = asyncio.run(service.submit_batch_job(BatchJobSubmitRequest(integration_id='gcs',scope_id='scope',
        payload={'source':'connector_monitor'},items=[{'object_identity':'bucket/hold/a.pdf','payload':{'path':'hold/a.pdf'}}])))
    assert result.job.state == 'completed'
    assert result.item_summary.total == 0
    assert result.job.payload['filterExcludedCount'] == 1
    assert not service.repo.list_outbox_records()


def test_filtered_connector_without_relative_paths_fails_instead_of_scanning():
    service,bus = setup_service()
    with pytest.raises(HTTPException):
        asyncio.run(service.submit_batch_job(BatchJobSubmitRequest(integration_id='gcs',scope_id='scope',
            items=[{'object_identity':'spitem://tenant/drive/id','payload':{'path':'spitem://tenant/drive/id'}}])))


def test_profile_validation_endpoint_rejects_invalid_syntax():
    client = TestClient(create_app())
    assert client.post('/api/v1/ui/policies/validate',json={'definition':{'protection_filter':'--filter merge /tmp/rules'}}).status_code == 422
    response = client.post('/api/v1/ui/policies/validate',json={'definition':{'protection_filter':'+ **'}})
    assert response.status_code == 200
    assert response.json()['always_excluded'] == ['di-quarantine']


def test_enumeration_skips_excluded_pages_before_applying_limit(monkeypatch):
    from dsx_connect_v2.api.routes import ui
    from types import SimpleNamespace
    pages = [{'objects':[{'identity':'bucket/a.txt','location':'a.txt'}], 'next_cursor':'next'},
             {'objects':[{'identity':'bucket/b.pdf','location':'b.pdf'}]}]
    limits = []
    def fetch(*args,**kwargs):
        limits.append(kwargs['limit'])
        return pages.pop(0)
    monkeypatch.setattr(ui,'_fetch_connector_objects_page',fetch)
    scope = SimpleNamespace(resource_selector='bucket',post_scan_policy={'protection_filter':'+ */\n+ *.pdf\n- *'})
    integration = SimpleNamespace(config={},platform='gcs')
    accept,_ = ui._protection_listing_predicate(scope,integration)
    objects,supported,count = ui._fetch_connector_object_listing('http://connector','connector',scope='bucket',max_items=1,accept=accept)
    assert [x['identity'] for x in objects] == ['bucket/b.pdf']
    assert supported and count == 2 and limits == [1,1]


@pytest.mark.parametrize(('platform','root','identity','item_payload','batch_payload'),[
    ('sharepoint','sharepoint://tenant/drive/','sharepoint://tenant/drive/sub/a.pdf',{'path':'spitem://tenant/drive/id'},{}),
    ('filesystem','/scan','a.pdf',{'path':'/scan/sub/a.pdf'},{}),
    ('azure_blob_storage','container/prefix','prefix/sub/a.pdf',{'path':'prefix/sub/a.pdf'},{'repositoryAsset':'container/prefix'}),
])
def test_monitor_scope_resolution_uses_real_paths(platform,root,identity,item_payload,batch_payload):
    service,bus = setup_service()
    cp = service.control_plane
    cp.create_integration(IntegrationCreate(integration_id='other',platform=platform,platform_key=platform,display_name='test'))
    cp.create_scope(ProtectedScopeCreate(scope_id='other',integration_id='other',scope_type='path',resource_selector=root,
        display_name='test',mode='monitor',post_scan_policy={'protection_filter':'- *.pdf'}))
    result = asyncio.run(service.submit_batch_job(BatchJobSubmitRequest(integration_id='other',payload={'source':'connector_monitor',**batch_payload},
        items=[{'object_identity':identity,'payload':item_payload}])))
    assert result.job.state == 'completed'
    assert result.job.scope_id == 'other'
    assert result.job.payload['filterExcludedCount'] == 1
    assert not service.repo.list_outbox_records()


def test_mixed_monitor_batch_applies_each_assets_profile():
    service,_ = setup_service()
    service.control_plane.create_scope(ProtectedScopeCreate(scope_id='second',integration_id='gcs',scope_type='path',resource_selector='second',
        display_name='second',mode='monitor',post_scan_policy={'protection_filter':'- *.pdf'}))
    result = asyncio.run(service.submit_batch_job(BatchJobSubmitRequest(integration_id='gcs',payload={'source':'connector_monitor'},items=[
        {'object_identity':'bucket/a.pdf','payload':{'path':'a.pdf'}},
        {'object_identity':'second/a.pdf','payload':{'path':'a.pdf'}}])))
    assert result.item_summary.total == 1
    assert service.repo.list_job_items(job_id=result.job.job_id)[0].object_identity == 'bucket/a.pdf'


def test_profile_with_invalid_filter_is_rejected_on_scope_creation():
    from pydantic import ValidationError
    service,_ = setup_service()
    with pytest.raises(HTTPException) as caught:
        service.control_plane.create_scope(ProtectedScopeCreate(integration_id='gcs',scope_type='path',resource_selector='invalid',
            display_name='invalid',mode='full_scan',post_scan_policy={'protection_filter':'--unknown value'}))
    assert caught.value.status_code == 400 or caught.value.status_code == 422


def test_filtered_enumeration_uses_post_and_requires_acknowledgement(monkeypatch):
    import io, json
    from dsx_connect_v2.api.routes import ui
    from fastapi import HTTPException
    requests = []
    response = {'scope': 'bucket', 'selection_applied': True, 'objects': []}
    def open_request(request, **kwargs):
        requests.append(request)
        return io.BytesIO(json.dumps(response).encode())
    monkeypatch.setattr(ui.urllib_request, 'urlopen', open_request)
    policy = {'protection_filter': '+ */\n+ *.pdf\n- *'}
    page = ui._fetch_connector_objects_page('http://connector', 'connector',
        scope='bucket', limit=5, cursor='next', protection_policy=policy)
    assert page['selection_applied']
    request = requests[0]
    assert request.method == 'POST' and request.full_url.endswith('/objects/query')
    assert json.loads(request.data) == {'scope': 'bucket', 'limit': 5, 'cursor': 'next', 'protection_policy': policy}
    response.pop('selection_applied')
    with pytest.raises(HTTPException, match='connector_did_not_apply_selection'):
        ui._fetch_connector_objects_page('http://connector', 'connector',
            scope='bucket', limit=5, cursor=None, protection_policy=policy)


def test_pushdown_requires_support_from_every_live_replica():
    from datetime import timedelta
    from types import SimpleNamespace
    from dsx_connect_v2.api.routes import ui
    scope = SimpleNamespace(post_scan_policy={'protection_filter': ''})
    integration = SimpleNamespace(config={'policy': {'protection_filter': '- *.txt'}})
    def instance(support, seconds=60):
        return SimpleNamespace(expires_at=ui.utcnow() + timedelta(seconds=seconds),
                               capabilities={'enumeration_filter': support}, labels={'selection':{'format':'rsync-filter-v3'}})
    assert ui._connector_selection_policy(scope, integration, []) is None
    assert ui._connector_selection_policy(scope, integration, [instance(True), instance(False)]) is None
    assert ui._connector_selection_policy(scope, integration, [instance(True), instance(False, -60)])['protection_filter'] == ''


@pytest.mark.parametrize('page', [None, {'unsupported': True}, {'status': 'error'}])
def test_filtered_enumeration_failure_never_becomes_unfiltered_fallback(monkeypatch, page):
    from dsx_connect_v2.api.routes import ui
    from fastapi import HTTPException
    monkeypatch.setattr(ui, '_fetch_connector_objects_page', lambda *a, **kw: page)
    with pytest.raises(HTTPException):
        ui._fetch_connector_object_listing('http://connector', 'connector', scope='root',
            max_items=10, protection_policy={})
