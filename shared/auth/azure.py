"""Azure Blob client composition; storage signing remains in the Azure SDK."""
import base64
import binascii
import importlib
import os

from shared.auth.contracts import AuthenticationError
from shared.auth.secrets import SecretSource


def _clean(value):
    return value.strip().strip('"').strip("'").replace("\\;", ";")


def _decode(value):
    try:
        decoded = base64.b64decode(value, validate=True).decode("utf-8")
        if "AccountName=" in decoded and ";" in decoded:
            return decoded
    except (binascii.Error, UnicodeDecodeError):
        pass
    return value


class AzureBlobAuthenticator:
    def __init__(self, *, connection_string=None, account_name=None, account_key=None,
                 account_url=None, credential=None):
        self.connection_string = connection_string or SecretSource(lambda: os.getenv("AZURE_STORAGE_CONNECTION_STRING"))
        self.account_name = account_name or SecretSource(lambda: os.getenv("AZURE_STORAGE_ACCOUNT_NAME"))
        self.account_key = account_key or SecretSource(lambda: os.getenv("AZURE_STORAGE_ACCOUNT_KEY"))
        self.account_url, self.credential = account_url, credential

    def create_client(self, **kwargs):
        try:
            blob = importlib.import_module("azure.storage.blob")
            if self.credential is not None:
                if not self.account_url:
                    raise AuthenticationError("azure_account_url_missing")
                return blob.BlobServiceClient(account_url=self.account_url, credential=self.credential, **kwargs)
            value = self.connection_string.read()
            if value:
                for candidate in dict.fromkeys((_clean(value), _clean(_decode(value)))):
                    try:
                        return blob.BlobServiceClient.from_connection_string(candidate, **kwargs)
                    except Exception:
                        pass
            # Preserve the legacy name/key fallback without introducing an implicit
            # switch to a different identity mechanism.
            name, key = self.account_name.read(), self.account_key.read()
            if name and key:
                credentials = importlib.import_module("azure.core.credentials")
                return blob.BlobServiceClient(account_url=f"https://{name}.blob.core.windows.net",
                                              credential=credentials.AzureNamedKeyCredential(name, key), **kwargs)
            raise AuthenticationError("azure_storage_credentials_missing_or_invalid")
        except AuthenticationError:
            raise
        except Exception:
            raise AuthenticationError("azure_client_authentication_failed") from None
