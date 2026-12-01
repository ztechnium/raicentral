"""Identity-provider signing keys below the minimum strength are refused."""

from __future__ import annotations

import base64
import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from rai_gateway.core.admin_oidc import AdminOidcVerifier
from rai_gateway.core.config import settings
from rai_gateway.core.errors import RaiException
from rai_gateway.sdk.jwks import JwksCache, verification_key


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _int(value: int) -> str:
    return _b64(value.to_bytes((value.bit_length() + 7) // 8, "big"))


def _rsa(bits: int) -> tuple[rsa.RSAPrivateKey, dict]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=bits)
    numbers = key.public_key().public_numbers()
    return key, {
        "kty": "RSA",
        "kid": "k1",
        "alg": "RS256",
        "n": _int(numbers.n),
        "e": _int(numbers.e),
    }


def _ec(curve: ec.EllipticCurve, crv: str) -> dict:
    numbers = ec.generate_private_key(curve).public_key().public_numbers()
    size = (curve.key_size + 7) // 8
    return {
        "kty": "EC",
        "crv": crv,
        "x": _b64(numbers.x.to_bytes(size, "big")),
        "y": _b64(numbers.y.to_bytes(size, "big")),
    }


def test_rsa_2048_and_p256_are_accepted():
    assert verification_key(_rsa(2048)[1], "RS256").key_size == 2048
    assert (
        verification_key(_ec(ec.SECP256R1(), "P-256"), "ES256").curve.name
        == "secp256r1"
    )


def test_rsa_below_2048_bits_is_refused():
    with pytest.raises(jwt.PyJWTError):
        verification_key(_rsa(1024)[1], "RS256")


def test_ec_curve_outside_the_allowlist_is_refused():
    with pytest.raises(jwt.PyJWTError):
        verification_key(_ec(ec.SECP256K1(), "secp256k1"), "ES256K")


# Signing the test token with a 1024-bit key is the point of this test.
@pytest.mark.filterwarnings("ignore::jwt.warnings.InsecureKeyLengthWarning")
def test_oidc_login_with_a_weak_idp_key_fails_closed(monkeypatch):
    private_key, jwk = _rsa(1024)
    monkeypatch.setattr(settings, "admin_oidc_issuer", "https://idp.example.com")
    monkeypatch.setattr(settings, "admin_oidc_audience", "rai-admin")
    monkeypatch.setattr(settings, "admin_oidc_jwks_url", "https://idp.example.com/jwks")
    cache = JwksCache(fetcher=lambda _url: {"keys": [jwk]})
    pem = private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    now = int(time.time())
    token = jwt.encode(
        {
            "iss": "https://idp.example.com",
            "aud": "rai-admin",
            "sub": "s",
            "email": "a@example.com",
            "iat": now,
            "exp": now + 600,
        },
        pem,
        algorithm="RS256",
        headers={"kid": "k1"},
    )
    with pytest.raises(RaiException):
        AdminOidcVerifier(jwks_cache=cache).verify_id_token(token)
