import json

import pytest
from fastapi.testclient import TestClient

from dsx_connect_v2.app import create_app
from dsx_connect_v2.config import settings
from dsx_connect_v2.control_plane.models import IntegrationCreate, ProtectedScopeCreate


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(settings, 'control_plane_backend', 'memory')
    monkeypatch.setattr(settings, 'job_bus_backend', 'memory')
    app = create_app()
    cp = app.state.control_plane_service
    for key in ['a', 'b', 'excluded']:
        cp.create_integration(IntegrationCreate(integration_id=key, platform='gcs', platform_key=key, display_name=key,
            config={'reader': {'default_strategy':'proxy','proxy':{'base_url':f'http://{key}','connector_name':'gcs'}}}))
    return app, cp, TestClient(app)


def listing(monkeypatch, datasets):
    from dsx_connect_v2.api.routes import ui
    calls = []
    def fetch(base, name, **kwargs):
        key = base.rstrip('/').split('//')[-1]
        calls.append((key, kwargs['cursor'], kwargs['limit']))
        start = int(kwargs['cursor'] or 0)
        names = datasets[key]
        end = start + kwargs['limit']
        return {'asset_type':'bucket','status':'success','assets':[{'id':n,'selector':n} for n in names[start:end]],
                'next_cursor':str(end) if end < len(names) else None}
    monkeypatch.setattr(ui, '_fetch_connector_assets', fetch)
    return calls


def test_multiple_connectors_paginate_without_duplicates_or_refetching_exhausted(env, monkeypatch):
    _, _, client = env
    calls = listing(monkeypatch, {'a':['a1','a2','a3'], 'b':['b1','b2']})
    cursors, seen = {}, []
    for _ in range(3):
        r = client.get('/api/v1/ui/assets/protected', params=[('integration_ids','a'),('integration_ids','b'),('limit',2),('cursors',json.dumps(cursors))])
        assert r.status_code == 200, r.text
        body = r.json()
        assert len(body['assets']) <= 2
        seen += [(asset['integration_id'],asset['selector']) for asset in body['assets']]
        cursors = body['next_cursors']
    assert seen == [('a','a1'),('a','a2'),('a','a3'),('b','b1'),('b','b2')]
    assert cursors == {'a':None,'b':None}
    assert calls == [('a',None,2),('a','2',2),('b',None,1),('b','1',2)]


def test_all_connectors_is_bounded_and_pending_connectors_continue_next_page(env, monkeypatch):
    _, _, client = env
    calls = listing(monkeypatch, {'a':['a1'], 'b':['b1'], 'excluded':['c1']})
    first = client.get('/api/v1/ui/assets/protected',params={'cursors':'{}','limit':1}).json()
    assert len(first['assets']) == 1
    assert calls == [('a',None,1)]
    second = client.get('/api/v1/ui/assets/protected',params={'cursors':json.dumps(first['next_cursors']),'limit':1}).json()
    assert second['assets'][0]['integration_id'] == 'b'
    assert calls == [('a',None,1),('b',None,1)]


@pytest.mark.parametrize('cursors',['[]','null','{"a":false}','invalid'])
def test_invalid_cursor_map_rejected(env,cursors):
    _, _, client = env
    assert client.get('/api/v1/ui/assets/protected',params={'cursors':cursors}).status_code == 422


def test_bulk_all_matching_across_selected_connectors_only(env, monkeypatch):
    _, cp, client = env
    calls = listing(monkeypatch, {'a':['a1','a2'], 'b':['b1']})
    r = client.post('/api/v1/ui/assets/bulk-protection/preview',json={
        'all_matching':True,'integration_ids':['a','b'],'policy':{'policy_id':'test'},
    })
    assert r.status_code == 200,r.text
    plan = r.json()
    assert plan['total'] == 3
    assert cp.list_scopes() == []
    result = client.post(f"/api/v1/ui/assets/bulk-protection/{plan['operation_id']}/apply")
    assert result.status_code == 202
    assert {(s.integration_id,s.resource_selector) for s in cp.list_scopes()} == {('a','a1'),('a','a2'),('b','b1')}
    assert all(key in ['a','b'] for key,_,_ in calls)


def test_scope_fallback_paginates_with_other_connectors(env, monkeypatch):
    from dsx_connect_v2.api.routes import ui
    _, cp, client = env
    for name in ['one','two','three']:
        cp.create_scope(ProtectedScopeCreate(integration_id='a',scope_type='path',resource_selector=name,display_name=name,mode='full_scan'))
    monkeypatch.setattr(ui,'_fetch_connector_assets',lambda *args,**kwargs:{'unsupported':True,'asset_type':'bucket','assets':[]})
    first=client.get('/api/v1/ui/assets/protected',params={'integration_ids':'a','cursors':'{}','limit':2}).json()
    assert len(first['assets']) == 2
    second=client.get('/api/v1/ui/assets/protected',params={'integration_ids':'a','cursors':json.dumps(first['next_cursors']),'limit':2}).json()
    assert len(second['assets']) == 1
    assert second['next_cursors'] == {'a':None}
    assert len({a['selector'] for a in first['assets']+second['assets']}) == 3


def test_cursor_for_removed_connector_does_not_leave_endless_next_page(env,monkeypatch):
    _, _, client = env
    calls=listing(monkeypatch, {'a':['a1']})
    result=client.get('/api/v1/ui/assets/protected',params={'integration_ids':'a','cursors':json.dumps({'a':None,'removed':'more'})}).json()
    assert result['next_cursors'] == {'a':None}
    assert result['assets'] == []
    assert calls == []


def test_schedule_filters_and_global_next_run_sort(env, monkeypatch):
    from datetime import datetime, timezone

    from dsx_connect_v2.api.routes import ui
    from dsx_connect_v2.control_plane.scan_schedules import ScanSchedule

    _, cp, client = env
    first, second, paused = [
        cp.create_scope(ProtectedScopeCreate(
            integration_id=integration, scope_type="path", resource_selector=name,
            display_name=name, mode=mode,
        ))
        for integration, name, mode in [
            ("a", "weekly", "full_scan"), ("b", "daily", "monitor"), ("a", "paused", "full_scan"),
        ]
    ]
    schedules = {
        scope.scope_id: ScanSchedule(
            scope_id=scope.scope_id, enabled=enabled, frequency="daily", local_time="02:00",
            timezone="UTC", next_run_at=datetime(2026, 11, day, 2, tzinfo=timezone.utc) if enabled else None,
            last_run_at=None, last_outcome=None, last_reason=None, last_job_id=None,
        )
        for scope, enabled, day in [(first, True, 12), (second, True, 11), (paused, False, 10)]
    }
    monkeypatch.setattr(ui, "_asset_scan_schedules", lambda *_: schedules)
    calls = listing(monkeypatch, {"a": ["weekly", "paused", "unscheduled"], "b": ["daily"]})
    url = "/api/v1/ui/assets/protected"
    params = {"schedule_status": "scheduled", "limit": 1, "cursors": "{}"}
    page_one = client.get(url, params=params).json()
    assert page_one["assets"][0]["matching_scope_id"] == second.scope_id
    assert page_one["assets"][0]["monitoring_configured"] is True
    assert page_one["assets"][0]["scan_schedule"]["next_run_at"].startswith("2026-11-11")
    page_two = client.get(url, params={**params, "cursors": json.dumps(page_one["next_cursors"])}).json()
    assert page_two["assets"][0]["matching_scope_id"] == first.scope_id
    assert client.get(url, params={**params, "next_run_order": "desc"}).json()["assets"][0]["matching_scope_id"] == first.scope_id
    assert client.get(url, params={**params, "monitoring": "off"}).json()["assets"][0]["matching_scope_id"] == first.scope_id
    assert client.get(url, params={"schedule_status": "paused"}).json()["assets"][0]["matching_scope_id"] == paused.scope_id
    assert calls == []

    discovered = client.get(url, params={"integration_id": "a", "schedule_status": "none"}).json()["assets"]
    assert [row["selector"] for row in discovered] == ["unscheduled"]


def test_protection_and_schedule_multiselects_use_or_within_and_between_filters(env, monkeypatch):
    from dsx_connect_v2.api.routes import ui
    from dsx_connect_v2.control_plane.models import ProtectedScopeUpdate
    from dsx_connect_v2.control_plane.scan_schedules import ScanSchedule
    _, cp, client = env
    active, paused = [cp.create_scope(ProtectedScopeCreate(integration_id='a',scope_type='path',resource_selector=name,display_name=name,mode='full_scan')) for name in ['active','paused']]
    schedules={scope.scope_id:ScanSchedule(scope_id=scope.scope_id,enabled=enabled,frequency='daily',local_time='12:00',timezone='UTC',next_run_at=None,last_run_at=None,last_outcome=None,last_reason=None,last_job_id=None) for scope,enabled in [(active,True),(paused,False)]}
    monkeypatch.setattr(ui,'_asset_scan_schedules',lambda *_:schedules)
    calls=listing(monkeypatch,{'a':['active','paused','unscheduled']})
    url='/api/v1/ui/assets/protected'
    base=[('integration_ids','a'),('schedule_statuses','scheduled'),('schedule_statuses','paused'),('limit',1)]
    first=client.get(url,params=base+[('cursors','{}')]).json()
    second=client.get(url,params=base+[('cursors',json.dumps(first['next_cursors']))]).json()
    assert {a['selector'] for a in first['assets']+second['assets']}=={'active','paused'}
    assert calls==[]  # Scheduled/paused scope views do not require cloud enumeration.
    params=[('integration_ids','a'),('schedule_statuses','paused'),('schedule_statuses','none'),('coverage_states','protected'),('coverage_states','unprotected')]
    both=client.get(url,params=params)
    assert both.status_code==200
    assert {a['selector'] for a in both.json()['assets']}=={'paused','unscheduled'}
    protected=client.get(url,params=params[:-2]+[('coverage_states','protected')]).json()
    assert [a['selector'] for a in protected['assets']]==['paused']
    cp.update_scope(paused.scope_id,ProtectedScopeUpdate(enabled=False))
    mixed=client.get(url,params=[('integration_ids','a'),('coverage_states','protected'),('coverage_states','disabled')]).json()
    assert {a['coverage_state'] for a in mixed['assets']}=={'protected','disabled'}
    assert client.get(url,params={'coverage_states':'invalid'}).status_code==422
    assert client.get(url,params={'schedule_statuses':'invalid'}).status_code==422


def test_mixed_schedule_choices_keep_known_scopes_when_discovery_fails(env,monkeypatch):
    from fastapi import HTTPException
    from dsx_connect_v2.api.routes import ui
    from dsx_connect_v2.control_plane.scan_schedules import ScanSchedule
    _,cp,client=env
    scope=cp.create_scope(ProtectedScopeCreate(integration_id='a',scope_type='path',resource_selector='known',display_name='Known',mode='full_scan'))
    schedule=ScanSchedule(scope_id=scope.scope_id,enabled=True,frequency='daily',local_time='12:00',timezone='UTC',next_run_at=None,last_run_at=None,last_outcome=None,last_reason=None,last_job_id=None)
    monkeypatch.setattr(ui,'_asset_scan_schedules',lambda *_:{scope.scope_id:schedule})
    def unavailable(*args,**kwargs): raise HTTPException(503,'Unavailable')
    monkeypatch.setattr(ui,'_fetch_connector_assets',unavailable)
    r=client.get('/api/v1/ui/assets/protected',params=[('integration_ids','a'),('schedule_statuses','scheduled'),('schedule_statuses','none'),('cursors','{}')])
    assert r.status_code==200
    assert [row['selector'] for row in r.json()['assets']]==['known']
    assert r.json()['failed_integrations'][0]['integration_id']=='a'


def test_configured_protection_filter_works_when_discovery_is_unavailable(env, monkeypatch):
    from dsx_connect_v2.api.routes import ui
    from dsx_connect_v2.control_plane.models import ProtectedScopeUpdate
    _, cp, client = env
    active, disabled = [cp.create_scope(ProtectedScopeCreate(
        integration_id='a', scope_type='path', resource_selector=name,
        display_name=name, mode='full_scan')) for name in ['active', 'disabled']]
    cp.update_scope(disabled.scope_id, ProtectedScopeUpdate(enabled=False))
    def unavailable(*args, **kwargs):
        raise AssertionError('Configured protection filters must not call discovery')
    monkeypatch.setattr(ui, '_fetch_connector_assets', unavailable)
    url = '/api/v1/ui/assets/protected'
    first = client.get(url, params={'coverage_states':'protected','cursors':'{}','limit':1})
    assert first.status_code == 200
    assert [a['matching_scope_id'] for a in first.json()['assets']] == [active.scope_id]
    mixed = client.get(url, params=[('coverage_states','protected'),('coverage_states','disabled'),('cursors','{}')])
    assert mixed.status_code == 200
    assert {a['coverage_state'] for a in mixed.json()['assets']} == {'protected','disabled'}


def test_monitoring_capability_is_enforced_on_both_scope_apis(env):
    from dsx_connect_v2.control_plane.models import IntegrationUpdate
    _, cp, client = env
    scope = cp.create_scope(ProtectedScopeCreate(integration_id='a',scope_type='path',resource_selector='bucket',display_name='bucket',mode='full_scan'))
    cp.update_integration('a', IntegrationUpdate(capability_monitor=False))
    for prefix in ['/api/v1/ui', '/api/v1/control-plane']:
        r = client.patch(f'{prefix}/scopes/{scope.scope_id}',json={'mode':'monitor'})
        assert r.status_code == 409
        assert r.json()['detail']['code'] == 'monitoring_not_supported'
        assert cp.get_scope_or_404(scope.scope_id).mode == 'full_scan'
    r = client.post('/api/v1/control-plane/scopes', json={
        'integration_id':'a','scope_type':'path','resource_selector':'other','display_name':'other','mode':'monitor'})
    assert r.status_code == 409
    listing = client.get('/api/v1/ui/assets/protected',params={'coverage_states':'protected'}).json()
    assert listing['assets'][0]['monitoring_supported'] is False
    cp.update_integration('a', IntegrationUpdate(capability_monitor=True))
    assert client.patch(f'/api/v1/ui/scopes/{scope.scope_id}',json={'mode':'monitor'}).status_code == 200
    cp.update_integration('a', IntegrationUpdate(capability_monitor=False))
    assert client.patch(f'/api/v1/ui/scopes/{scope.scope_id}',json={'mode':'full_scan'}).status_code == 200
