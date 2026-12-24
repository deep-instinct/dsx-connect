"""AWS native credential-chain composition (keys, profiles, roles or web identity)."""
import importlib

from shared.auth.contracts import AuthenticationError


class AWSSDKAuthenticator:
    def __init__(self, service="s3", *, profile_name=None):
        self.service, self.profile_name = service, profile_name

    def create_client(self, **kwargs):
        try:
            boto3 = importlib.import_module("boto3")
            if self.profile_name:
                return boto3.Session(profile_name=self.profile_name).client(self.service, **kwargs)
            # Keep boto's default chain and its automatic role/session refresh.
            return boto3.client(self.service, **kwargs)
        except Exception:
            raise AuthenticationError("aws_client_authentication_failed") from None
