"""
CSRF Protection for Cookie-Authenticated Requests

Phase 20: Browser Session Security
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Optional

from fastapi import HTTPException, Request

from rai_gateway.core.config import settings


class CSRFProtection:
    """
    CSRF protection for cookie-authenticated mutations.

    Uses the double-submit cookie pattern:
    1. Set a CSRF token in a readable cookie
    2. Require the same token in a custom header for mutations
    3. Verify both match and are signed with server secret
    """

    COOKIE_NAME = "rai_csrf"
    HEADER_NAME = "x-csrf-token"

    @staticmethod
    def generate_token() -> str:
        """Generate a new CSRF token."""
        # Token format: <random>.<signature>
        random_part = secrets.token_urlsafe(32)
        signature = CSRFProtection._sign(random_part)
        return f"{random_part}.{signature}"

    @staticmethod
    def _sign(value: str) -> str:
        """Sign a value with the JWT secret."""
        key = settings.jwt_secret_key.encode("utf-8")
        data = value.encode("utf-8")
        h = hmac.new(key, data, hashlib.sha256)
        return h.hexdigest()[:32]  # 128-bit tag

    @staticmethod
    def verify_token(token: str) -> bool:
        """Verify a CSRF token is valid."""
        if not token or "." not in token:
            return False

        parts = token.rsplit(".", 1)
        if len(parts) != 2:
            return False

        random_part, provided_sig = parts
        expected_sig = CSRFProtection._sign(random_part)

        # Constant-time comparison
        return hmac.compare_digest(provided_sig, expected_sig)


_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})


def enforce_cookie_csrf(request: Request) -> None:
    """Require the double-submit CSRF token on a request authenticated by a cookie.

    Call this exactly where a session cookie is chosen as the credential. Browsers
    attach cookies automatically, so a state-changing request authenticated that way
    must also send ``X-CSRF-Token`` matching the ``rai_csrf`` cookie, with a valid
    signature. Requests authenticated by an Authorization header or a request-body
    token never reach this check.
    """
    if request.method in _SAFE_METHODS:
        return
    cookie_token = request.cookies.get(CSRFProtection.COOKIE_NAME) or ""
    header_token = request.headers.get(CSRFProtection.HEADER_NAME) or ""
    if not cookie_token or not header_token:
        raise HTTPException(
            status_code=403,
            detail={
                "error": "CSRF_TOKEN_MISSING",
                "message": "Cookie-authenticated requests need the X-CSRF-Token header",
            },
        )
    if not hmac.compare_digest(
        cookie_token, header_token
    ) or not CSRFProtection.verify_token(cookie_token):
        raise HTTPException(
            status_code=403,
            detail={"error": "CSRF_TOKEN_INVALID", "message": "CSRF token is invalid"},
        )


def set_csrf_cookie(response, csrf_token: Optional[str] = None) -> str:
    """
    Set CSRF token cookie. Returns the token value.

    Call this after login/refresh to set the CSRF token.
    """
    from fastapi import Response

    if csrf_token is None:
        csrf_token = CSRFProtection.generate_token()

    if isinstance(response, Response):
        response.set_cookie(
            key=CSRFProtection.COOKIE_NAME,
            value=csrf_token,
            httponly=False,  # Must be readable by JavaScript
            secure=settings.auth_cookie_secure,
            samesite=settings.auth_cookie_samesite,
            max_age=settings.auth_refresh_token_days * 86400,  # Same as refresh token
            path="/",
        )

    return csrf_token
