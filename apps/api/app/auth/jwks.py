"""Access to Better Auth's JWKS endpoint.

Better Auth's JWT plugin publishes its public keys at ``<BASE_URL>/api/auth/jwks``
(ADR-007). One client per URL, cached for the process: the keys "can be cached
indefinitely" per the plugin's documentation, and rotation arrives with a grace
period, so a stale key costs one fetch after the first unknown ``kid``.
"""

from functools import lru_cache
from typing import Final

from jwt import PyJWK, PyJWKClient

from app.config import Settings

JWKS_PATH: Final = "/api/auth/jwks"


@lru_cache
def _client(jwks_url: str) -> PyJWKClient:
    """One JWKS client per endpoint; PyJWKClient caches keys internally."""
    return PyJWKClient(jwks_url)


def get_signing_key(settings: Settings, token: str) -> PyJWK:
    """Fetch (or reuse) the JWKS and return the key whose ``kid`` the token names.

    Tests replace this function with an in-process stub (decision P4-4): no test
    talks to a live Better Auth server.
    """
    jwks_url = f"{settings.better_auth_url.rstrip('/')}{JWKS_PATH}"
    return _client(jwks_url).get_signing_key_from_jwt(token)
