"""GCS application composition: select authentication outside repository operations."""
from dataclasses import dataclass
from typing import Callable

from shared.auth.google import GoogleStorageAuthenticator
from connectors.google_cloud_storage.gcs_client import GCSClient


def create_gcs_client(config=None, *, credentials_file=None) -> GCSClient:
    if config is None and credentials_file is None:
        from connectors.google_cloud_storage.config import ConfigManager
        config = ConfigManager.get_config()
    path = credentials_file if credentials_file is not None else getattr(config, "google_application_credentials", None)
    return GCSClient(sdk_auth=GoogleStorageAuthenticator(credentials_file=path or None))


@dataclass(frozen=True)
class GCSConnections:
    storage: GCSClient
    asset_client: Callable
    subscriber_client: Callable


def create_gcs_connections(config) -> GCSConnections:
    auth = GoogleStorageAuthenticator(credentials_file=config.google_application_credentials or None)
    return GCSConnections(GCSClient(sdk_auth=auth), auth.create_asset_client, auth.create_subscriber_client)
