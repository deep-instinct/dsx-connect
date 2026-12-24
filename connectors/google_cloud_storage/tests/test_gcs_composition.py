import os
from types import SimpleNamespace

import pytest

from connectors.google_cloud_storage.composition import create_gcs_connections
from connectors.google_cloud_storage.config import ConfigManager, GoogleCloudStorageConnectorConfig
from connectors.google_cloud_storage.gcs_client import GCSClient
from shared.auth.google import GoogleStorageAuthenticator


def test_repository_client_requires_injection_and_does_not_select_authentication():
    with pytest.raises(TypeError):
        GCSClient()
    sdk_client = object()
    auth = SimpleNamespace(create_client=lambda: sdk_client)
    assert GCSClient(sdk_auth=auth)._get_client() is sdk_client


def test_composition_passes_explicit_credentials_to_all_google_clients(monkeypatch):
    import shared.auth.google as google_auth
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", "/ambient/other.json")
    calls, loads = [], []
    credentials = object()

    def load(path, scopes):
        loads.append((path, scopes))
        return credentials, "test-project"

    class Storage:
        SCOPE = ("storage-scope",)

        def __init__(self, **kwargs):
            calls.append(("storage", kwargs))

    modules = {
        "google.auth": SimpleNamespace(load_credentials_from_file=load),
        "google.cloud.storage": SimpleNamespace(Client=Storage),
        "google.cloud.asset_v1": SimpleNamespace(AssetServiceClient=lambda **kwargs: calls.append(("asset", kwargs))),
        "google.cloud.pubsub_v1": SimpleNamespace(SubscriberClient=lambda **kwargs: calls.append(("subscriber", kwargs))),
    }
    monkeypatch.setattr(google_auth.importlib, "import_module", lambda name: modules[name])
    connections = create_gcs_connections(SimpleNamespace(google_application_credentials="/selected/wif.json"))
    assert not calls and not loads  # Composition remains lazy.
    connections.storage._get_client()
    connections.asset_client()
    connections.subscriber_client(client_options={"api_endpoint": "pubsub.example"})
    assert [name for name, _ in calls] == ["storage", "asset", "subscriber"]
    assert all(options["credentials"] is credentials for _, options in calls)
    assert all(path == "/selected/wif.json" for path, _ in loads)
    assert calls[-1][1]["client_options"] == {"api_endpoint": "pubsub.example"}
    assert os.environ["GOOGLE_APPLICATION_CREDENTIALS"] == "/ambient/other.json"


def test_adc_auxiliary_clients_keep_native_discovery(monkeypatch):
    import shared.auth.google as google_auth
    calls = []
    module = SimpleNamespace(AssetServiceClient=lambda **kwargs: calls.append(kwargs),
                             SubscriberClient=lambda **kwargs: calls.append(kwargs))
    monkeypatch.setattr(google_auth.importlib, "import_module", lambda name: module)
    auth = GoogleStorageAuthenticator()
    auth.create_asset_client()
    auth.create_subscriber_client()
    assert calls == [{}, {}]


def test_config_reload_preserves_existing_process_credential_reference(monkeypatch, tmp_path):
    env_file = tmp_path / ".env.local"
    env_file.write_text("GOOGLE_APPLICATION_CREDENTIALS=selected.json\n")
    monkeypatch.setenv("DSXCONNECTOR_ENV_FILE", str(env_file))
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", "/ambient/existing.json")
    assert ConfigManager.reload_config().google_application_credentials == "/ambient/existing.json"
    assert os.environ["GOOGLE_APPLICATION_CREDENTIALS"] == "/ambient/existing.json"


@pytest.mark.asyncio
async def test_runtime_credential_update_rebinds_consumers_without_global_env_change(monkeypatch):
    import connectors.google_cloud_storage.google_cloud_storage_connector as connector
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", "/ambient/existing.json")
    old = connector.gcs_client
    monkeypatch.setattr(connector, "gcs_connections", connector.gcs_connections)
    monkeypatch.setattr(connector, "gcs_client", old)
    monkeypatch.setattr(connector, "gcs_reader", connector.gcs_reader)
    monkeypatch.setattr(connector, "gcs_discoverer", connector.gcs_discoverer)
    cfg = connector.config.model_copy(deep=True)
    cfg.monitor = False
    monkeypatch.setattr(connector, "config", cfg)
    monkeypatch.setattr(ConfigManager, "_config", cfg)
    monkeypatch.setattr(ConfigManager, "persist_runtime_overrides", lambda updates: (False, "test"))
    await connector.config_update_handler({"google_application_credentials": "/selected/new.json"})
    assert connector.gcs_client is not old
    assert connector.gcs_reader.client is connector.gcs_client
    assert connector.gcs_discoverer.client is connector.gcs_client
    assert os.environ["GOOGLE_APPLICATION_CREDENTIALS"] == "/ambient/existing.json"
