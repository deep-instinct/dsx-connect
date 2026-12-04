from __future__ import annotations

import base64
import json
from typing import Optional, Sequence

import httpx

from shared.dsx_logging import dsx_logging
from shared.auth.contracts import TokenProvider
from shared.auth.entra import EntraAuthSettings, EntraTokenProvider
from shared.auth.http import BearerAuthenticator, authenticated_async_client


class MSGraphClientBase:
    """Minimal wrapper around MSAL + httpx for Microsoft Graph."""

    GRAPH_BASE = "https://graph.microsoft.com/v1.0"

    def __init__(
        self,
        tenant_id: str = "",
        client_id: str = "",
        client_secret: str = "",
        *,
        authority: str = "https://login.microsoftonline.com",
        verify: httpx._types.VerifyTypes = True,
        timeout: float = 30.0,
        log_token_claims: bool = False,
        token_provider: TokenProvider | None = None,
        owns_token_provider: bool = True,
        explicit_auth_origins: tuple[str, ...] = (),
    ):
        self._token_provider = token_provider or EntraTokenProvider(
            EntraAuthSettings(tenant_id=tenant_id, client_id=client_id, authority=authority),
            legacy_secret=client_secret, verify=verify,
        )
        self._owns_token_provider = owns_token_provider
        self._explicit_auth_origins = explicit_auth_origins
        self._verify = verify
        self._timeout = timeout
        self._log_token_claims = log_token_claims

        self._client_session: Optional[httpx.AsyncClient] = None
        self._claims_logged_scopes: set[tuple[str, ...]] = set()

    async def get_access_token(self, scopes: Optional[Sequence[str]] = None) -> str:
        """Compatibility bridge for subscriptions and alternate SharePoint audiences."""
        scopes_tuple = tuple(scopes or ["https://graph.microsoft.com/.default"])
        token = (await self._token_provider.get_token(scopes_tuple)).token
        if self._log_token_claims and scopes_tuple not in self._claims_logged_scopes:
            try:
                _, claims = self._decode_jwt(token)
                dsx_logging.info("Graph token claims: aud=%s appid=%s tid=%s scopes=%s",
                                 claims.get("aud"), claims.get("appid"), claims.get("tid"),
                                 claims.get("roles") or claims.get("scp"))
                self._claims_logged_scopes.add(scopes_tuple)
            except Exception:
                pass
        return token

    @staticmethod
    def _decode_jwt(token: str) -> tuple[dict, dict]:
        """Decode a JWT without verification (for logging claims only)."""
        header_b64, payload_b64, _ = token.split(".")

        def _pad(b: str) -> bytes:
            return base64.urlsafe_b64decode(b + "===")

        header = json.loads(_pad(header_b64).decode("utf-8"))
        payload = json.loads(_pad(payload_b64).decode("utf-8"))
        return header, payload

    # ---------------------- HTTP helpers ----------------------
    async def get_client(self) -> httpx.AsyncClient:
        if self._client_session is None:
            limits = httpx.Limits(max_connections=20, max_keepalive_connections=10)
            self._client_session = authenticated_async_client(
                BearerAuthenticator(self._token_provider, ("https://graph.microsoft.com/.default",)),
                self.GRAPH_BASE, explicit_auth_origins=self._explicit_auth_origins,
                verify=self._verify,
                timeout=self._timeout,
                limits=limits,
                http2=True,
            )
        return self._client_session

    async def close(self):
        if self._client_session is not None:
            await self._client_session.aclose()
            self._client_session = None
        if self._owns_token_provider:
            await self._token_provider.close()

    def graph_url(self, path: str) -> str:
        return f"{self.GRAPH_BASE}/{path.lstrip('/')}"

    async def auth_headers(
        self,
        scopes: Optional[Sequence[str]] = None,
        extra: Optional[dict] = None,
    ) -> dict:
        token = await self.get_access_token(scopes)
        headers = {"Authorization": f"Bearer {token}"}
        if extra:
            headers.update(extra)
        return headers
