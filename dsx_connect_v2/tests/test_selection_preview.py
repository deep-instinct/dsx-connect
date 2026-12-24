"""Selection previews evaluate draft rules without saving or scanning files."""
import pytest
from fastapi.testclient import TestClient
from dsx_connect_v2.app import create_app
from dsx_connect_v2.api.routes import ui
from dsx_connect_v2.config import settings
from dsx_connect_v2.control_plane.models import IntegrationCreate, ProtectedScopeCreate


@pytest.fixture
def preview(monkeypatch):
    monkeypatch.setattr(settings, 'control_plane_backend', 'memory')
    monkeypatch.setattr(settings, 'job_bus_backend', 'memory')
    app = create_app()
    cp = app.state.control_plane_service
    cp.create_integration(IntegrationCreate(integration_id='preview', platform='gcs',
        platform_key='preview', display_name='Preview'))
    cp.create_scope(ProtectedScopeCreate(scope_id='preview', integration_id='preview',
        scope_type='path', resource_selector='bucket', display_name='Preview bucket',
        mode='monitor', post_scan_policy={'protection_filter':'- *.pdf'}))
    return TestClient(app), app


def test_preview_uses_draft_rules_and_quarantine_without_saving_or_scanning(preview, monkeypatch):
    client, app = preview
    before = app.state.control_plane_service.get_scope_or_404('preview').model_dump()
    calls = []
    def fetch(*args, **kwargs):
        calls.append(kwargs)
        return {'objects':[{'identity':'bucket/a.pdf'}, {'identity':'bucket/b.txt'},
                           {'identity':'bucket/hold/c.pdf'}]}
    monkeypatch.setattr(ui, '_fetch_connector_objects_page', fetch)
    response = client.post('/api/v1/ui/policies/test-selection', json={'scope_id':'preview',
        'definition':{'protection_filter':'+ */\n+ *.pdf\n- *',
                      'non_compliance':{'quarantine_target':{'path':'hold'}}}})
    assert response.status_code == 200, response.text
    data = response.json()
    assert [(x['path'],x['included']) for x in data['samples']] == [('a.pdf',True)]
    assert data['included'] == 1
    assert not data['has_more']
    assert app.state.control_plane_service.get_scope_or_404('preview').model_dump() == before
    assert app.state.job_service.list_jobs() == []
    assert calls[0]['limit'] == 100 and 'protection_policy' not in calls[0]


def test_preview_is_bounded_and_reports_more_files(preview, monkeypatch):
    client, _ = preview
    monkeypatch.setattr(ui, '_fetch_connector_objects_page', lambda *a, **kw:
        {'objects':[{'identity':f'bucket/file-{i}.txt'} for i in range(30)]})
    data = client.post('/api/v1/ui/policies/test-selection', json={
        'scope_id':'preview', 'definition':{'protection_filter':''}}).json()
    assert len(data['samples']) == 10 and data['included'] == 10 and data['has_more']


def test_preview_bounds_empty_pages_and_rejects_stalled_cursor(preview, monkeypatch):
    client, _ = preview
    calls = []
    def fetch(*a, **kw):
        calls.append(kw)
        return {'objects':[], 'next_cursor':str(len(calls))}
    monkeypatch.setattr(ui, '_fetch_connector_objects_page', fetch)
    response = client.post('/api/v1/ui/policies/test-selection',json={'scope_id':'preview'})
    assert response.status_code == 200
    assert response.json()['pages'] == 12 and response.json()['has_more']
    assert len(calls) == 12 and all(0 < x['timeout_seconds'] <= 5 for x in calls)
    monkeypatch.setattr(ui, '_fetch_connector_objects_page', lambda *a, **kw: {'objects':[], 'next_cursor':'same'})
    assert client.post('/api/v1/ui/policies/test-selection',json={'scope_id':'preview'}).status_code == 502


def test_preview_rejects_invalid_rules_before_listing(preview, monkeypatch):
    client, _ = preview
    def unexpected(*a, **kw):
        pytest.fail('Invalid rules must not enumerate files')
    monkeypatch.setattr(ui, '_fetch_connector_objects_page', unexpected)
    assert client.post('/api/v1/ui/policies/test-selection', json={
        'scope_id':'preview','definition':{'protection_filter':'--unknown value'}}).status_code == 422
    assert client.post('/api/v1/ui/policies/test-selection', json={'scope_id':'missing'}).status_code == 404
    assert client.post('/api/v1/ui/policies/test-selection', json={'scope_id':'preview','subpath':'folder'}).status_code == 422


def test_folder_selection_is_defined_by_rules_and_skips_excluded_pages(preview, monkeypatch):
    client, _ = preview
    pages = iter([{'objects':[{'identity':'bucket/other/a.txt'}],'next_cursor':'next'},
                  {'objects':[{'identity':'bucket/dsx-connect/a.txt'}, {'identity':'bucket/dsx-connect/nested/b.txt'}]}])
    def fetch(*a, **kw):
        assert kw['scope'] == 'bucket'
        return next(pages)
    monkeypatch.setattr(ui, '_fetch_connector_objects_page', fetch)
    response = client.post('/api/v1/ui/policies/test-selection', json={
        'scope_id':'preview','definition':{'protection_filter':'+ /dsx-connect/***\n- *'}})
    assert response.status_code == 200, response.text
    assert [row['path'] for row in response.json()['samples']] == ['dsx-connect/a.txt','dsx-connect/nested/b.txt']
    assert response.json()['pages'] == 2


def test_preview_pushes_draft_rules_to_capable_connector(preview, monkeypatch):
    client, _ = preview
    policy = {'protection_filter':'+ /dsx-connect/***\n- *'}
    monkeypatch.setattr(ui, '_connector_selection_policy', lambda scope, integration, instances: scope.post_scan_policy)
    def fetch(*a, **kw):
        assert kw['scope'] == 'bucket' and kw['limit'] == 10
        assert kw['protection_policy']['protection_filter'] == policy['protection_filter']
        return {'objects':[{'identity':'bucket/dsx-connect/a.txt'}],'selection_applied':True}
    monkeypatch.setattr(ui, '_fetch_connector_objects_page', fetch)
    response = client.post('/api/v1/ui/policies/test-selection', json={'scope_id':'preview','definition':policy})
    assert response.status_code == 200, response.text
    assert response.json()['filter_execution'] == 'connector'


def test_preview_preserves_collected_samples_when_later_page_times_out(preview, monkeypatch):
    client, _ = preview
    pages = iter([{'objects':[{'identity':'bucket/a.txt'}],'next_cursor':'next'},None])
    monkeypatch.setattr(ui, '_fetch_connector_objects_page',lambda *a,**kw:next(pages))
    response = client.post('/api/v1/ui/policies/test-selection',json={'scope_id':'preview'})
    assert response.status_code == 200, response.text
    data = response.json()
    assert len(data['samples']) == 1 and data['has_more'] and data['warning']


def test_preview_and_profile_validation_accept_bare_folder_filter(preview, monkeypatch):
    client, app = preview
    monkeypatch.setattr(ui, '_fetch_connector_objects_page', lambda *a, **kw: {'objects':[
        {'identity':'bucket/dsx-connect/new.pdf'},
        {'identity':'bucket/dsx-connect/sub/excluded.pdf'},
        {'identity':'bucket/other/excluded.pdf'}]})
    policy = {'protection_filter':'dsx-connect/*'}
    assert client.post('/api/v1/ui/policies/validate',json={'definition':policy}).status_code == 200
    response = client.post('/api/v1/ui/policies/test-selection',json={'scope_id':'preview','definition':policy})
    assert response.status_code == 200, response.text
    assert [s['path'] for s in response.json()['samples']] == ['dsx-connect/new.pdf']
    assert app.state.control_plane_service.get_scope_or_404('preview').post_scan_policy['protection_filter'] == '- *.pdf'
    assert not app.state.job_service.list_jobs()
