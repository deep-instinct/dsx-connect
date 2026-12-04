"""Composition settings for authenticated HTTP connections, independent of consumers."""
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from shared.auth.entra import EntraAuthSettings, EntraTokenProvider
from shared.auth.http import BearerAuthenticator, HeaderAuthenticator, HmacAuthenticator
from shared.auth.secrets import SecretReference, SecretSource


class HttpAuthSettings(BaseModel):
    method: Literal["header", "hmac", "entra"]
    header_name: str = "Authorization"
    prefix: str = ""
    credential: SecretReference | None = None
    key_id: SecretReference | None = None
    entra: EntraAuthSettings | None = None
    scopes: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def required_fields(self):
        if self.method in {"header", "hmac"} and self.credential is None:
            raise ValueError("credential_reference_required")
        if self.method == "hmac" and self.key_id is None:
            raise ValueError("hmac_key_id_reference_required")
        if self.method == "entra" and (self.entra is None or not self.scopes):
            raise ValueError("entra_settings_and_scopes_required")
        return self


def build_request_authenticator(settings: HttpAuthSettings, *, verify=True):
    if settings.method == "header":
        return HeaderAuthenticator(settings.header_name, SecretSource.reference(settings.credential), prefix=settings.prefix)
    if settings.method == "hmac":
        return HmacAuthenticator(SecretSource.reference(settings.key_id), SecretSource.reference(settings.credential))
    return BearerAuthenticator(EntraTokenProvider(settings.entra, verify=verify), settings.scopes)
