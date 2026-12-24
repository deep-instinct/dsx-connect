"""Reusable outbound authenticators for repositories and DSX service connections."""
from urllib.parse import urlsplit

import httpx

from shared.auth.contracts import AuthenticationError, RequestAuthenticator, TokenProvider
from shared.auth.hmac import make_hmac_header
from shared.auth.secrets import SecretSource


class HeaderAuthenticator:
    requires_body = False

    async def close(self):
        pass

    def __init__(self, name: str, value: SecretSource, *, prefix: str = "", optional: bool = False):
        self.name, self.value, self.prefix, self.optional = name, value, prefix, optional
        self.header_names = (name,)

    def headers_sync(self, method="", url="", body=None):
        value = self.value.read()
        if not value:
            if self.optional:
                return {}
            raise AuthenticationError("credential_missing")
        if "\r" in value or "\n" in value:
            raise AuthenticationError("invalid_header_credential")
        return {self.name: self.prefix + value}

    async def headers(self, method, url, body=None):
        return self.headers_sync(method, url, body)


class BearerAuthenticator:
    requires_body = False
    header_names = ("Authorization",)

    def __init__(self, provider: TokenProvider, scopes):
        self.provider, self.scopes = provider, tuple(scopes)

    async def close(self):
        await self.provider.close()

    async def headers(self, method, url, body=None):
        token = await self.provider.get_token(self.scopes)
        if not isinstance(token.token, str) or not token.token or "\r" in token.token or "\n" in token.token:
            raise AuthenticationError("invalid_access_token")
        return {"Authorization": "Bearer " + token.token}


class HmacAuthenticator:
    requires_body = True
    header_names = ("Authorization",)

    async def close(self):
        pass

    def __init__(self, key_id: SecretSource, secret: SecretSource, *, optional=False):
        self.key_id, self.secret, self.optional = key_id, secret, optional

    def headers_sync(self, method, url, body=None):
        key_id, secret = self.key_id.read(), self.secret.read()
        if not key_id or not secret:
            if self.optional:
                return {}
            raise AuthenticationError("hmac_credentials_missing")
        parts = urlsplit(url)
        path = parts.path + ("?" + parts.query if parts.query else "")
        return {"Authorization": make_hmac_header(key_id, secret, method, path, body)}

    async def headers(self, method, url, body=None):
        return self.headers_sync(method, url, body)


class HttpxAuthentication(httpx.Auth):
    """Bind an authenticator to an origin so it cannot be reused for another API.

    Use a separate instance per destination. Redirects should be disabled for
    custom-header/HMAC authentication. Standard Authorization headers are removed
    by httpx on cross-origin redirects (used by Graph's signed download URLs).
    """

    def __init__(self, authenticator: RequestAuthenticator, origin: str, *, explicit_auth_origins=()):
        self.authenticator = authenticator
        self.origin = self._origin(httpx.URL(origin))
        self.explicit_auth_origins = {self._origin(httpx.URL(value)) for value in explicit_auth_origins}
        self.requires_request_body = authenticator.requires_body

    @staticmethod
    def _origin(url):
        return url.scheme, url.host, url.port

    async def async_auth_flow(self, request):
        if self._origin(request.url) != self.origin:
            if self._origin(request.url) in self.explicit_auth_origins and "Authorization" in request.headers:
                yield request
                return
            raise AuthenticationError("authentication_origin_mismatch")
        # Preserve an explicitly supplied alternate-audience token (SharePoint REST).
        if "Authorization" not in request.headers:
            request.headers.update(await self.authenticator.headers(
                request.method, str(request.url), request.content if self.requires_request_body else None,
            ))
        yield request


def authenticated_async_client(authenticator, origin, *, explicit_auth_origins=(), **kwargs):
    """Compose an httpx client with origin-bound auth and redirect header hygiene."""
    adapter = HttpxAuthentication(authenticator, origin, explicit_auth_origins=explicit_auth_origins)
    hooks = {name: list(values) for name, values in kwargs.pop("event_hooks", {}).items()}

    async def protect_redirect(request):
        if adapter._origin(request.url) not in {adapter.origin, *adapter.explicit_auth_origins}:
            # httpx removes Authorization itself, but custom enrollment/API-key
            # headers need equivalent protection on cross-origin redirects.
            for name in getattr(authenticator, "header_names", ("Authorization",)):
                request.headers.pop(name, None)

    hooks.setdefault("request", []).append(protect_redirect)
    return httpx.AsyncClient(auth=adapter, event_hooks=hooks, **kwargs)
