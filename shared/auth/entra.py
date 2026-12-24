"""Entra token acquisition, caching and credential lifecycle, independent of Graph."""
from __future__ import annotations

import asyncio
import importlib
import os
import math
import time
from typing import Literal

from pydantic import BaseModel

from shared.auth.contracts import AccessToken, AuthenticationError
from shared.auth.secrets import SecretReference, SecretSource


class EntraAuthSettings(BaseModel):
    method: Literal["client_secret", "certificate", "workload_identity", "managed_identity"] = "client_secret"
    tenant_id: str = ""
    client_id: str = ""
    authority: str = "https://login.microsoftonline.com"
    secret: SecretReference | None = None
    private_key: SecretReference | None = None
    certificate_thumbprint: str = ""
    certificate_passphrase: SecretReference | None = None
    federated_token: SecretReference | None = None


class EntraTokenProvider:
    """One provider per identity; caches and credentials are never shared globally."""

    def __init__(self, settings: EntraAuthSettings, *, legacy_secret: str = "", verify=True):
        self.settings = settings.model_copy(deep=True)
        self._legacy_secret = SecretSource.literal(legacy_secret)
        self._verify = verify
        self._app = None
        self._credential = None
        self._cache = {}
        self._lock = asyncio.Lock()
        self._fingerprint = None

    def _client_credential(self):
        settings = self.settings
        if settings.method == "client_secret":
            value = settings.secret.read() if settings.secret else self._legacy_secret.read()
            if not value:
                raise AuthenticationError("client_secret_missing")
            return value
        if settings.method == "certificate":
            if not settings.private_key or not settings.certificate_thumbprint:
                raise AuthenticationError("certificate_configuration_missing")
            value = {"private_key": settings.private_key.read(), "thumbprint": settings.certificate_thumbprint}
            if settings.certificate_passphrase:
                value["passphrase"] = settings.certificate_passphrase.read()
            return value
        reference = settings.federated_token
        if reference is None:
            path = os.getenv("AZURE_FEDERATED_TOKEN_FILE")
            if not path:
                raise AuthenticationError("federated_token_reference_missing")
            reference = SecretReference(file=path)
        # MSAL invokes this on demand. Do not capture a projected token's contents:
        # Kubernetes rotates that file independently of access-token expiry.
        return {"client_assertion": reference.read}

    def _ensure_app(self):
        settings = self.settings
        if not settings.tenant_id or not settings.client_id:
            raise AuthenticationError("entra_identity_missing")
        credential = self._client_credential()
        # A file/env secret or certificate rotation must also invalidate MSAL's cache.
        # Federated assertions are dynamic callables and need no application rebuild.
        fingerprint = None if settings.method == "workload_identity" else credential
        if self._app is None or fingerprint != self._fingerprint:
            msal = importlib.import_module("msal")
            self._app = msal.ConfidentialClientApplication(
                settings.client_id, authority=f"{settings.authority.rstrip('/')}/{settings.tenant_id}",
                client_credential=credential, verify=self._verify,
            )
            self._fingerprint = fingerprint
            self._cache.clear()

    async def get_token(self, scopes) -> AccessToken:
        scopes = tuple(sorted(set(scopes)))
        if not scopes:
            raise AuthenticationError("token_scopes_missing")
        async with self._lock:
            try:
                if self.settings.method == "managed_identity":
                    if self._credential is None:
                        try:
                            module = importlib.import_module("azure.identity.aio")
                        except ImportError:
                            raise AuthenticationError("managed_identity_dependency_missing") from None
                        self._credential = module.ManagedIdentityCredential(client_id=self.settings.client_id or None)
                else:
                    # Includes file IO and initial OIDC discovery, both potentially blocking.
                    await asyncio.to_thread(self._ensure_app)
                now = time.time()
                cached = self._cache.get(scopes)
                if cached and now < cached.expires_at - 60:
                    return cached
                if self.settings.method == "managed_identity":
                    result = await self._credential.get_token(*scopes)
                    token = AccessToken(result.token, float(result.expires_on))
                else:
                    result = await asyncio.to_thread(self._app.acquire_token_for_client, scopes=list(scopes))
                    if not result.get("access_token"):
                        codes = result.get("error_codes") or []
                        code = "client_secret_expired" if 7000222 in codes else "token_acquisition_failed"
                        raise AuthenticationError(code)
                    token = AccessToken(result["access_token"], now + float(result.get("expires_in", 3600)))
                if not isinstance(token.token, str) or not token.token or not math.isfinite(token.expires_at) or token.expires_at <= time.time():
                    raise AuthenticationError("invalid_access_token")
                self._cache[scopes] = token
                return token
            except AuthenticationError:
                raise
            except Exception:
                raise AuthenticationError("token_acquisition_failed") from None

    async def close(self):
        if self._credential is not None:
            await self._credential.close()
            self._credential = None
        self._cache.clear()


def build_entra_provider(config, *, tenant_id="", client_id="", client_secret="", verify=True):
    """Composition boundary: common settings take precedence over legacy aliases."""
    settings = getattr(config, "repository_auth", None) or EntraAuthSettings()
    settings = settings.model_copy(deep=True)
    settings.tenant_id = settings.tenant_id or tenant_id or os.getenv("AZURE_TENANT_ID", "")
    settings.client_id = settings.client_id or client_id or os.getenv("AZURE_CLIENT_ID", "")
    return EntraTokenProvider(settings, legacy_secret=client_secret, verify=verify)
