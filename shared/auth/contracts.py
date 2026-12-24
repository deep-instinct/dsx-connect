"""Provider-neutral authentication contracts. No connector imports belong here."""
from dataclasses import dataclass, field
from typing import Protocol, Sequence


class AuthenticationError(RuntimeError):
    """A safe diagnostic code; provider responses and credentials are never included."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class AccessToken:
    token: str = field(repr=False)
    expires_at: float


class TokenProvider(Protocol):
    async def get_token(self, scopes: Sequence[str]) -> AccessToken: ...

    async def close(self) -> None: ...


class RequestAuthenticator(Protocol):
    requires_body: bool

    async def headers(self, method: str, url: str, body: bytes | None = None) -> dict[str, str]: ...

    async def close(self) -> None: ...


class SdkClientAuthenticator(Protocol):
    """Supply a native authenticated SDK client, retaining its refresh/signing chain."""

    def create_client(self, **kwargs) -> object: ...
