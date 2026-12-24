import shutil,subprocess
from pathlib import Path
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from dsx_connect_v2.app import create_app
from dsx_connect_v2.config import settings
from dsx_connect_v2.control_plane.models import IntegrationCreate, ProtectedScopeCreate
from dsx_connect_v2.api.routes import ui

@pytest.fixture
def subpaths(monkeypatch):
    monkeypatch.setattr(settings,'control_plane_backend','memory')
    monkeypatch.setattr(settings,'job_bus_backend','memory')
    app=create_app();cp=app.state.control_plane_service
    cp.create_integration(IntegrationCreate(integration_id='gcs',platform='gcs',platform_key='test',display_name='GCS',capability_enumerate=True,capability_monitor=False))
    monkeypatch.setattr(ui,'_connector_asset_endpoint',lambda *a:('http://connector','gcs'))
    calls=[]
    def fetch(*a,**kw):calls.append(kw);return {'objects':[]}
    monkeypatch.setattr(ui,'_fetch_connector_objects_page',fetch)
    return TestClient(app),app,calls


def body(path='team-a'):
    return {'integration_id':'gcs','parent_selector':'bucket','subpath':path,
            'definition':{'policy_id':'shared','protection_filter':'staging/*',
              'malicious_verdict':{'action':'detect_only','quarantine_target':{'path':'di-quarantine'}}}}


def test_empty_prefix_can_be_protected_without_scanning(subpaths):
    client,app,calls=subpaths
    for name in ['team-a','team-b']:
        r=client.post('/api/v1/ui/assets/protected-subpath',json=body(name))
        assert r.status_code==200,r.text
        assert r.json()['resource_selector']=='bucket/'+name
        assert r.json()['post_scan_policy']==body(name)['definition']
    assert [c['scope'] for c in calls]==['bucket/team-a','bucket/team-b']
    assert all(c['limit']==1 and c['timeout_seconds']==5 for c in calls)
    assert not app.state.job_service.list_jobs()


@pytest.mark.parametrize('path',['../outside','a/../b','a//b','/absolute','a/*','a/**','a?','a[bc]','gs://other/x','a\\b','%2e%2e/outside',''])
def test_invalid_subpath_never_contacts_provider(subpaths,path):
    client,app,calls=subpaths
    assert client.post('/api/v1/ui/assets/protected-subpath',json=body(path)).status_code==422
    assert not calls and not app.state.control_plane_service.list_scopes()


def test_overlap_does_not_replace_existing_protection(subpaths):
    client,app,calls=subpaths
    cp=app.state.control_plane_service
    old=cp.create_scope(ProtectedScopeCreate(integration_id='gcs',scope_id='existing',scope_type='path',resource_selector='bucket',display_name='Existing bucket',mode='full_scan'))
    r=client.post('/api/v1/ui/assets/protected-subpath',json=body())
    assert r.status_code==409 and 'Existing bucket' in r.json()['detail']
    assert not calls and cp.get_scope_or_404('existing')==old


def test_monitoring_and_failed_provider_do_not_create_scopes(subpaths,monkeypatch):
    client,app,calls=subpaths
    assert client.post('/api/v1/ui/assets/protected-subpath',json={**body(),'mode':'monitor'}).status_code==409
    def fail(*a,**kw):raise HTTPException(502,'Provider unavailable')
    monkeypatch.setattr(ui,'_fetch_connector_objects_page',fail)
    assert client.post('/api/v1/ui/assets/protected-subpath',json=body()).status_code==502
    assert not app.state.control_plane_service.list_scopes()


def test_graph_and_filesystem_literal_roots():
    assert ui._protected_subpath_selector('sharepoint://tenant/drive/','team files/staging','sharepoint')=='sharepoint://tenant/drive/team%20files/staging'
    assert ui._protected_subpath_selector('/mnt/root','team-a','filesystem')=='/mnt/root/team-a'


@pytest.mark.skipif(shutil.which('node') is None,reason='Node unavailable')
def test_browser_subpath_root_validation_matches_backend(tmp_path):
    html=(Path(__file__).resolve().parents[1]/'dsx_connect_v2/ui/operator_console.html').read_text()
    code=html[html.index('    function subpathRoot('):html.index('    function updateSubpathPreview(')]
    script=tmp_path/'subpath.cjs'
    script.write_text("const assert=require('node:assert/strict');\n"+code+'''
assert.equal(subpathRoot('bucket/','team-a/staging'),'bucket/team-a/staging');
assert.equal(subpathRoot('sharepoint://tenant/drive/','team files'),'sharepoint://tenant/drive/team%20files');
for(const input of ['','../bad','a/../b','a//b','/bad','a/*','a?','a[bc]','gs://other/x','a\\\\b','%2e%2e/bad']) assert.throws(()=>subpathRoot('bucket',input),undefined,input);
''')
    r=subprocess.run(['node',str(script)],capture_output=True,text=True)
    assert r.returncode==0,r.stderr


def test_created_prefix_is_visible_in_configured_protected_view(subpaths):
    client,app,_=subpaths
    created=client.post('/api/v1/ui/assets/protected-subpath',json={**body(),'display_name':'My prefix'}).json()
    r=client.get('/api/v1/ui/assets/protected',params={'integration_id':'gcs','coverage_state':'protected',
        'asset_filter_mode':'contains','asset_filter_value':created['resource_selector']})
    assert r.status_code==200,r.text
    rows=r.json()['assets']
    assert len(rows)==1 and rows[0]['matching_scope_id']==created['scope_id']
    assert rows[0]['selector']=='bucket/team-a'
    assert rows[0]['coverage_state']=='protected'
