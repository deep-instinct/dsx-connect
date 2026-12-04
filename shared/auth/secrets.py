"""Local secret sources. Resolve references at use time, never in logs or reprs."""
import os
from pathlib import Path
from typing import Callable

from pydantic import BaseModel, model_validator

from shared.auth.contracts import AuthenticationError


class SecretReference(BaseModel):
    env: str | None = None
    file: str | None = None

    @model_validator(mode="after")
    def exactly_one_source(self):
        if bool(self.env) == bool(self.file):
            raise ValueError("secret_reference_requires_one_env_or_file")
        return self

    def read(self) -> str:
        try:
            value = os.environ.get(self.env, "") if self.env else Path(self.file).read_text().strip()
        except (OSError, UnicodeError):
            raise AuthenticationError("secret_reference_unreadable") from None
        if not value:
            raise AuthenticationError("secret_reference_empty")
        return value


class SecretSource:
    def __init__(self, reader: Callable[[], str | None]):
        self._reader = reader

    @classmethod
    def literal(cls, value: str | None):
        return cls(lambda: value)

    @classmethod
    def reference(cls, reference: SecretReference):
        return cls(reference.read)

    def read(self) -> str:
        try:
            return self._reader() or ""
        except AuthenticationError:
            raise
        except Exception:
            raise AuthenticationError("secret_resolution_failed") from None
