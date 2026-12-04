import base64
from types import SimpleNamespace

import pytest

from shared.auth.aws import AWSSDKAuthenticator
from shared.auth.google import GoogleStorageAuthenticator
from shared.auth.azure import AzureBlobAuthenticator
from shared.auth.contracts import AuthenticationError
from shared.auth.secrets import SecretReference, SecretSource


def test_aws_uses_native_chain_and_preserves_client_options(monkeypatch):
    from shared.auth import aws
    calls = []
    sdk = SimpleNamespace(client=lambda *args, **kwargs: calls.append((args, kwargs)) or "authenticated")
    monkeypatch.setattr(aws.importlib, "import_module", lambda name: sdk)
    assert AWSSDKAuthenticator().create_client(endpoint_url="https://s3.example", verify=False) == "authenticated"
    assert calls == [(("s3",), {"endpoint_url": "https://s3.example", "verify": False})]


def test_google_explicit_file_supports_external_account_credentials_without_env_mutation(monkeypatch):
    from shared.auth import google
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", "/existing/default.json")
    credentials = object()
    calls = []

    class Client:
        SCOPE = ("storage",)

        def __init__(self, **kwargs):
            calls.append(kwargs)

    def load(path, scopes):
        assert path == "/mounted/wif.json" and scopes == ("storage",)
        return credentials, "project"

    modules = {"google.cloud.storage": SimpleNamespace(Client=Client),
               "google.auth": SimpleNamespace(load_credentials_from_file=load)}
    monkeypatch.setattr(google.importlib, "import_module", lambda name: modules[name])
    GoogleStorageAuthenticator(credentials_file="/mounted/wif.json").create_client()
    assert calls == [{"credentials": credentials, "project": "project"}]
    import os
    assert os.environ["GOOGLE_APPLICATION_CREDENTIALS"] == "/existing/default.json"


def test_google_default_chain_is_delegated_to_sdk(monkeypatch):
    from shared.auth import google
    calls = []
    monkeypatch.setattr(google.importlib, "import_module", lambda name: SimpleNamespace(
        Client=lambda **kwargs: calls.append(kwargs) or "adc-client"))
    assert GoogleStorageAuthenticator().create_client() == "adc-client"
    assert calls == [{}]


@pytest.mark.parametrize("encoded", [False, True])
def test_azure_connection_string_reference_is_resolved_in_authenticator(monkeypatch, tmp_path, encoded):
    from shared.auth import azure
    connection = "AccountName=test;AccountKey=secret;DefaultEndpointsProtocol=https"
    path = tmp_path / "connection"
    path.write_text(base64.b64encode(connection.encode()).decode() if encoded else connection)
    calls = []

    def create(value, **kwargs):
        if "AccountName=" not in value:
            raise ValueError("invalid")
        calls.append(value)
        return "blob-client"

    monkeypatch.setattr(azure.importlib, "import_module", lambda name: SimpleNamespace(
        BlobServiceClient=SimpleNamespace(from_connection_string=create)))
    auth = AzureBlobAuthenticator(connection_string=SecretSource.reference(SecretReference(file=str(path))))
    assert auth.create_client() == "blob-client"
    assert calls == [connection]


def test_azure_sdk_token_credential_is_injected_unchanged(monkeypatch):
    from shared.auth import azure
    credential = object()
    calls = []
    monkeypatch.setattr(azure.importlib, "import_module", lambda name: SimpleNamespace(
        BlobServiceClient=lambda **kwargs: calls.append(kwargs) or "identity-client"))
    assert AzureBlobAuthenticator(account_url="https://test.blob.core.windows.net", credential=credential).create_client() == "identity-client"
    assert calls[0]["credential"] is credential


def test_sdk_initialization_error_does_not_disclose_credential(monkeypatch):
    from shared.auth import aws

    def fail(name):
        raise RuntimeError("PRIVATE-CREDENTIAL")

    monkeypatch.setattr(aws.importlib, "import_module", fail)
    with pytest.raises(AuthenticationError) as exc:
        AWSSDKAuthenticator().create_client()
    assert "PRIVATE-CREDENTIAL" not in str(exc.value)


def test_repository_clients_accept_opaque_authenticated_sdk_clients(monkeypatch):
    from connectors.aws_s3.aws_s3_client import AWSS3Client
    from connectors.google_cloud_storage.gcs_client import GCSClient
    from connectors.azure_blob_storage.azure_blob_storage_client import AzureBlobClient
    clients = []

    class Auth:
        def create_client(self, **kwargs):
            client = object()
            clients.append(client)
            return client

    assert AWSS3Client(sdk_auth=Auth()).s3_client is clients[-1]
    gcs = GCSClient(sdk_auth=Auth())
    assert gcs._get_client() is clients[-1]
    assert AzureBlobClient(sdk_auth=Auth()).service_client is clients[-1]
