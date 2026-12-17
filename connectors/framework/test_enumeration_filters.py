"""Connector protocol and default-policy resolution for filtered enumeration."""
import json

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from connectors.framework.base_config import BaseConnectorConfig
from connectors.framework.dsx_connector import DSXConnector, DSXAConnectorRouter
from shared.models.connector_models import ObjectListingResponse


@pytest.fixture
def connector(monkeypatch, tmp_path):
    monkeypatch.setenv('DSXCONNECTOR_DATA_DIR', str(tmp_path))
    return DSXConnector(BaseConnectorConfig(name='test-filter-connector',
        connector_url='http://connector', dsx_connect_url='http://core'))


def test_query_rejects_unsupported_handler_and_advertises_real_support(connector):
    async def legacy(scope='', limit=1000, cursor=None):
        return ObjectListingResponse(scope=scope)
    connector.object_listing(legacy)
    assert not connector._ng_capabilities()['enumeration_filter']
    app = FastAPI()
    app.include_router(DSXAConnectorRouter(connector))
    response = TestClient(app).post('/test-filter-connector/objects/query', json={'scope': 'root'})
    assert response.status_code == 409


def test_query_routes_selection_and_retains_legacy_get(connector):
    seen = []
    async def filtered(scope='', limit=1000, cursor=None, *, protection_policy=None):
        seen.append((scope, limit, cursor, protection_policy))
        return ObjectListingResponse(scope=scope, selection_applied=protection_policy is not None)
    connector.object_listing(filtered)
    connector.connector_config.protection_restriction = '- archive/***'
    assert connector._ng_capabilities()['enumeration_filter']
    labels = connector._ng_registration_payload()['labels']
    assert labels['selection']['protection_restriction'] == '- archive/***'
    app = FastAPI()
    app.include_router(DSXAConnectorRouter(connector))
    client = TestClient(app)
    policy = {'protection_filter': '+ */\n+ *.pdf\n- *'}
    response = client.post('/test-filter-connector/objects/query', json={
        'scope': 'root', 'limit': 2, 'cursor': 'next', 'protection_policy': policy})
    assert response.status_code == 200 and response.json()['selection_applied']
    assert seen[-1] == ('root', 2, 'next', policy)
    assert client.get('/test-filter-connector/objects', params={'scope': 'root'}).status_code == 200
    assert seen[-1][-1] is None
    assert client.post('/test-filter-connector/objects/query', json={
        'protection_policy': {'protection_filter': '--unknown value'}}).status_code == 422


@pytest.mark.asyncio
async def test_monitor_scopes_resolve_defaults_and_explicit_empty_override(connector, monkeypatch):
    connector._ng_registered_integration_id = 'integration'
    def handler(request):
        if request.url.path.endswith('/integrations/integration'):
            return httpx.Response(200, json={'enabled': True, 'config': {
                'policy': {'protection_filter': '- *.txt'}}})
        return httpx.Response(200, json=[
            {'scope_id': 'inherited', 'integration_id': 'integration', 'enabled': True,
             'mode': 'monitor', 'post_scan_policy': {}},
            {'scope_id': 'overridden', 'integration_id': 'integration', 'enabled': True,
             'mode': 'monitor', 'post_scan_policy': {'protection_filter': ''}},
            {'scope_id': 'off', 'integration_id': 'integration', 'enabled': False, 'mode': 'monitor'},
        ])
    monkeypatch.setattr(connector, '_control_plane_client', lambda **_: httpx.AsyncClient(
        transport=httpx.MockTransport(handler)))
    scopes = await connector.enabled_monitor_scopes()
    assert [s['scope_id'] for s in scopes] == ['inherited', 'overridden']
    assert scopes[0]['protection_policy']['protection_filter'] == '- *.txt'
    assert scopes[1]['protection_policy']['protection_filter'] == ''
