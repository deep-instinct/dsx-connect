"""Google Storage authentication through ADC or an explicit Google credential file."""
import importlib
import os

from shared.auth.contracts import AuthenticationError


class GoogleStorageAuthenticator:
    def __init__(self, *, credentials_file=None, project=None):
        self.credentials_file, self.project = credentials_file, project

    def create_client(self, **kwargs):
        try:
            storage = importlib.import_module("google.cloud.storage")
            if self.credentials_file:
                auth = importlib.import_module("google.auth")
                credentials, project = auth.load_credentials_from_file(
                    self.credentials_file, scopes=storage.Client.SCOPE,
                )
                # Supports service-account and external-account/WIF JSON alike.
                # No process-global environment mutation is needed for this client.
                return storage.Client(credentials=credentials,
                                      project=self.project or project or os.getenv("GOOGLE_CLOUD_PROJECT") or os.getenv("GCLOUD_PROJECT"),
                                      **kwargs)
            if self.project:
                kwargs["project"] = self.project
            return storage.Client(**kwargs)
        except Exception:
            raise AuthenticationError("google_client_authentication_failed") from None


    def _auxiliary_credentials(self):
        if not self.credentials_file:
            return {}
        auth = importlib.import_module("google.auth")
        credentials, _ = auth.load_credentials_from_file(
            self.credentials_file, scopes=("https://www.googleapis.com/auth/cloud-platform",),
        )
        return {"credentials": credentials}

    def create_asset_client(self, **kwargs):
        try:
            module = importlib.import_module("google.cloud.asset_v1")
            return module.AssetServiceClient(**self._auxiliary_credentials(), **kwargs)
        except Exception:
            raise AuthenticationError("google_asset_authentication_failed") from None

    def create_subscriber_client(self, **kwargs):
        try:
            module = importlib.import_module("google.cloud.pubsub_v1")
            return module.SubscriberClient(**self._auxiliary_credentials(), **kwargs)
        except Exception:
            raise AuthenticationError("google_pubsub_authentication_failed") from None
