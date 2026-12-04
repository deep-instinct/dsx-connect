"""Legacy DSX enrollment exchange, reusable without connector framework imports."""
import asyncio
import time

from shared.auth.contracts import AccessToken, AuthenticationError
from shared.auth.http import HeaderAuthenticator, authenticated_async_client


class DSXEnrollmentTokenProvider:
    def __init__(self, token_url, enrollment_source, *, verify=True):
        self.token_url, self.enrollment_source, self.verify = token_url, enrollment_source, verify
        self._token = None
        self._lock = asyncio.Lock()

    def update(self, data):
        if isinstance(data, dict) and data.get("access_token"):
            try:
                self._token = AccessToken(str(data["access_token"]), time.time() + max(0, int(data.get("expires_in") or 0)))
            except (TypeError, ValueError):
                raise AuthenticationError("invalid_enrollment_response") from None

    def peek(self):
        return self._token.token if self._token else None

    async def get_token(self, scopes=()):
        if scopes:
            raise AuthenticationError("enrollment_scopes_not_supported")
        async with self._lock:
            if self._token and time.time() < self._token.expires_at - 5:
                return self._token
            try:
                auth = HeaderAuthenticator("X-Enrollment-Token", self.enrollment_source)
                async with authenticated_async_client(auth, self.token_url, verify=self.verify, timeout=10) as client:
                    response = await client.post(self.token_url)
                    response.raise_for_status()
                    data = response.json()
                    if not isinstance(data, dict) or not data.get("access_token"):
                        raise AuthenticationError("invalid_enrollment_response")
                    self.update(data)
                    if self._token and self._token.expires_at > time.time():
                        return self._token
                    raise AuthenticationError("invalid_enrollment_response")
            except AuthenticationError:
                raise
            except Exception:
                raise AuthenticationError("enrollment_exchange_failed") from None

    async def close(self):
        self._token = None
