"""JWT verification for Better Auth-issued tokens.

Decision P4-3: ``better_auth_url`` is the required issuer and audience. The
algorithm allowlist follows RFC 8725 §3.1 — anything outside it is rejected before
signature verification. PyJWKClient selects the key by the token's ``kid``.
"""

from typing import Any, Final

import jwt

from app.auth import jwks
from app.config import Settings

ALGORITHMS: Final[tuple[str, ...]] = ("EdDSA", "ES256", "PS256", "RS256")
REQUIRED_CLAIMS: Final[list[str]] = ["exp", "iat", "sub"]


def verify_token(settings: Settings, token: str) -> dict[str, Any]:
    """Verify signature, issuer, audience, expiry and required claims.

    Raises ``jwt.InvalidTokenError`` (or a subclass) for anything that fails;
    the caller translates that into a 401 envelope.
    """
    signing_key = jwks.get_signing_key(settings, token)
    return jwt.decode(
        token,
        signing_key.key,
        algorithms=list(ALGORITHMS),
        issuer=settings.better_auth_url,
        audience=settings.better_auth_url,
        options={"require": REQUIRED_CLAIMS},
    )
