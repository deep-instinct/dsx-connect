"""Reusable authentication contracts, secret references and request adapters.

Provider SDK dependencies are imported lazily by their authenticators.
"""
from shared.auth.contracts import AccessToken, AuthenticationError, RequestAuthenticator, TokenProvider
from shared.auth.secrets import SecretReference, SecretSource

__all__ = ["AccessToken", "AuthenticationError", "RequestAuthenticator", "TokenProvider", "SecretReference", "SecretSource"]
