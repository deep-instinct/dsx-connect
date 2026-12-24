import pytest
from fastapi.testclient import TestClient
from dsx_connect_v2.app import create_app
from dsx_connect_v2.config import settings
from dsx_connect_v2.control_plane.models import IntegrationCreate, ProtectedScopeCreate
from dsx_connect_v2.api.routes import ui

@pytest.fixture
def partial_assets(monkeypatch):
    monkeypatch.setattr(settings,'control_plane_backend','memory')
    monkeypatch.setattr(settings,'job_bus_backend','memory')
    app=create_app();cp=app.state.control_plane_service
    cp.create_integration(IntegrationCreate(integration_id='gcs',platform='gcs',platform_key='test',display_name='GCS',capability_enumerate=True,capability_read=True))
    for scope_id,path,name,enabled in [('support','bucket/support','PDF policy',True),('services','bucket/services','Office policy',True),('disabled','empty/sub','Disabled policy',False),('other','bucket-other/sub','Other policy',True)]:
        cp.create_scope(ProtectedScopeCreate(integration_id='gcs',scope_id=scope_id,scope_type='path',resource_selector=path,display_name=scope_id,mode='full_scan',enabled=enabled,post_scan_policy={'policy_id':scope_id,'display_name':name}))
    monkeypatch.setattr(ui,'_connector_asset_endpoint',lambda *a:('http://connector','gcs'))
    monkeypatch.setattr(ui,'_fetch_connector_assets',lambda *a,**kw:{'asset_type':'bucket','source':'all','status':'success','assets':[{'id':s,'selector':s,'display_name':s} for s in ['bucket','bucket/support','bucket-not-a-prefix','empty']]})
    return TestClient(app),cp


def test_discovery_and_table_report_partial_with_profiles_and_no_parent_scope(partial_assets):
    client,cp=partial_assets
    discovered=client.get('/api/v1/ui/integrations/gcs/assets?source=all').json()['assets']
    assert discovered[0]['coverage_state']=='partial'
    assert discovered[0]['matching_scope_id'] is None
    assert [x['profile_name'] for x in discovered[0]['protected_subpaths']]==['Office policy','PDF policy']
    assert discovered[1]['coverage_state']=='protected' and not discovered[1]['protected_subpaths']
    assert discovered[2]['coverage_state']=='unprotected' and not discovered[2]['protected_subpaths']
    assert discovered[3]['coverage_state']=='unprotected'
    assert discovered[3]['protected_subpaths'][0]['enabled'] is False
    r=client.get('/api/v1/ui/assets/protected?integration_id=gcs&coverage_states=partial')
    assert r.status_code==200,r.text
    assert [a['selector'] for a in r.json()['assets']]==['bucket']
    assert r.json()['assets'][0]['protected_subpaths']==discovered[0]['protected_subpaths']
    blocked=client.post('/api/v1/control-plane/scopes',json={'integration_id':'gcs','scope_type':'path','resource_selector':'bucket','display_name':'Parent','mode':'full_scan'})
    assert blocked.status_code==409
    assert len(cp.list_scopes())==4


def test_graph_prefix_boundaries_use_normalized_paths():
    from types import SimpleNamespace
    scope=SimpleNamespace(scope_type='path',resource_selector='sharepoint://tenant/drive/team/child',display_name='Child',scope_id='s',post_scan_policy={'display_name':'Profile'},enabled=True,normalized_selector='/sharepoint:/tenant/drive/team/child')
    assert ui._coverage_for_selector('sharepoint://tenant/drive/team/',[scope])==('partial',None)
    assert ui._coverage_for_selector('sharepoint://tenant/drive/tea',[scope])==('unprotected',None)
