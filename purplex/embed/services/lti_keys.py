"""Purplex's own LTI key: an RSA key pair, one for every platform.

The private half (LTI_TOOL_PRIVATE_KEY) signs what Purplex sends a platform;
the public half is published at /embed/lti/jwks/ for platforms to check it.
The key ID is the RFC 7638 thumbprint of the public key, so it changes with
the key and never has to be configured.
"""

import base64
import hashlib
import json
from dataclasses import dataclass
from functools import lru_cache

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from jwt.algorithms import RSAAlgorithm

ALGORITHM = "RS256"
# What is accepted, and what a new key gets.
MIN_KEY_BITS = 2048
NEW_KEY_BITS = 3072


@dataclass(frozen=True)
class ToolKey:
    kid: str
    private_key: rsa.RSAPrivateKey
    # The public half as a JWK, ``kid`` included.
    public_jwk: dict[str, str]


def thumbprint(jwk: dict[str, str]) -> str:
    """The RFC 7638 SHA-256 thumbprint of an RSA public key."""
    members = {name: jwk[name] for name in ("e", "kty", "n")}
    canonical = json.dumps(members, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


@lru_cache(maxsize=2)
def _load(pem: str) -> ToolKey:
    try:
        key = serialization.load_pem_private_key(pem.encode(), password=None)
    except (ValueError, TypeError):
        # Not chained: the message must never carry part of the key.
        key = None
    if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < MIN_KEY_BITS:
        raise ImproperlyConfigured(
            f"LTI_TOOL_PRIVATE_KEY is not an RSA private key (PEM, {MIN_KEY_BITS} "
            "bits or more, no password)"
        )
    public = RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    jwk = {"kty": "RSA", "n": public["n"], "e": public["e"]}
    kid = thumbprint(jwk)
    return ToolKey(
        kid=kid,
        private_key=key,
        public_jwk={**jwk, "alg": ALGORITHM, "use": "sig", "kid": kid},
    )


def tool_key() -> ToolKey | None:
    """The configured key, or None when LTI_TOOL_PRIVATE_KEY is unset.

    Raises:
        ImproperlyConfigured: The setting is not a usable RSA private key.
    """
    # An environment variable often holds the newlines as a literal \n, and
    # some loaders of environment files keep the quotes.
    pem = settings.LTI_TOOL_PRIVATE_KEY.strip("'\" ").replace("\\n", "\n").strip()
    return _load(pem) if pem else None


def key_id(pem: str) -> str:
    return _load(pem.strip()).kid


def jwks() -> dict[str, list[dict[str, str]]]:
    """The public key set platforms fetch (empty while no key is set)."""
    key = tool_key()
    return {"keys": [key.public_jwk] if key else []}


def generate_private_key() -> str:
    """A new private key, as PEM."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=NEW_KEY_BITS)
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
