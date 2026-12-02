"""Cryptographic primitives matching the SJTU sports frontend."""

from __future__ import annotations

import base64
import json
import secrets
from typing import Any

from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.serialization import load_der_public_key

SCHOOL_RSA_PUBLIC_KEY_B64 = (
    "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAxmMSeXxh4BRwq8alvM1U"
    "4V9S/kO7+DBGRMxTEI7SW56prHjRCWVyW2gvFnXaayNwrlqkG8LgTbHKYOS1hA7F"
    "4aQ2KhGg/pdN8DGV4+KILJ4ATh4fKxr7XjOF4DW+Q3xhPGQEJ9ide+4bOjKRO8Kf"
    "M8olJgz++YSnCjI+ncq0BBypGhC4cIMFeO6uQjDEI5VzTI0Y3iFWkQ3eVPFePl0P"
    "ExeZQn6oDRr1nKvYo7dAdBwOjcbQsz2iuT45bU1mMBXiB8hkXBAa/Gs/HzH7P7so"
    "bihlVIjwMpr91qE4/2vTBRRDw/kMdgjArofTVAROIYIN1Aq6J+Mgw/zyL+Az/8aF"
    "dwIDAQAB"
)

_SESSION_KEY_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_RSA_PKCS1_MAX_CHUNK_BYTES = 117


def js_json(obj: Any) -> str:
    """Serialize *obj* identically to ``JSON.stringify`` without whitespace."""
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def generate_session_key(rng: Any = secrets) -> str:
    """Generate a 16-char AES session key using the frontend's ``getKey()`` rule.

    The frontend draws ``Math.ceil(35 * Math.random())`` across a 36-char
    alphabet, so indices ``1..35`` are picked and ``'0'`` never appears.
    """
    chars: list[str] = []
    for _ in range(16):
        if hasattr(rng, "randbelow"):
            idx = 1 + rng.randbelow(35)
        elif hasattr(rng, "randint"):
            idx = rng.randint(1, 35)
        else:
            idx = 1 + int(rng.randrange(35))
        chars.append(_SESSION_KEY_CHARS[idx])
    return "".join(chars)


def _load_rsa_public_key(public_key_b64: str) -> RSAPublicKey:
    der = base64.b64decode(public_key_b64)
    key = load_der_public_key(der)
    if not isinstance(key, RSAPublicKey):
        raise TypeError("Expected an RSA public key")
    return key


def rsa_encrypt_b64(
    text: str,
    public_key_b64: str = SCHOOL_RSA_PUBLIC_KEY_B64,
) -> str:
    """Encrypt *text* with RSA PKCS#1 v1.5 and return Base64 ciphertext."""
    public_key = _load_rsa_public_key(public_key_b64)
    raw = text.encode("utf-8")
    if len(raw) <= _RSA_PKCS1_MAX_CHUNK_BYTES:
        encrypted = public_key.encrypt(raw, padding.PKCS1v15())
        return base64.b64encode(encrypted).decode("ascii")

    chunks = [
        raw[offset : offset + _RSA_PKCS1_MAX_CHUNK_BYTES]
        for offset in range(0, len(raw), _RSA_PKCS1_MAX_CHUNK_BYTES)
    ]
    encrypted_all = b"".join(
        public_key.encrypt(chunk, padding.PKCS1v15()) for chunk in chunks
    )
    return base64.b64encode(encrypted_all).decode("ascii")


def aes_gcm_encrypt(plain: str, key: str, iv: bytes | None = None) -> str:
    """Encrypt *plain* with AES-GCM (12-byte IV, 128-bit tag) as ``b64(iv).b64(ct+tag)``."""
    iv_bytes = secrets.token_bytes(12) if iv is None else iv
    if len(iv_bytes) != 12:
        raise ValueError("AES-GCM IV must be 12 bytes")
    key_bytes = key.encode("utf-8")
    ct_and_tag = AESGCM(key_bytes).encrypt(iv_bytes, plain.encode("utf-8"), None)
    iv_b64 = base64.b64encode(iv_bytes).decode("ascii")
    ct_b64 = base64.b64encode(ct_and_tag).decode("ascii")
    return f"{iv_b64}.{ct_b64}"
