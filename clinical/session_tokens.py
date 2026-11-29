"""
clinical/session_tokens.py
──────────────────────────
DATA-11 cutover: the bearer-token format for database-authenticated sessions.

A session credential is 256 random bits (`secrets.token_bytes(32)`), carried to the browser as 43 characters of unpadded URL-safe
base64. The database stores only `sha256(token)`; it never stores the token, and the application never stores it anywhere but the
caller's cookie. The token is therefore NOT derivable from anything at rest (a stolen backup or a SQL-injection read of `sessions`
yields hashes of 256-bit values, which cannot be replayed), and it is not a row identifier (`session_id` stays an internal key that
authenticates nothing).

This module touches no database and holds no state, so the same functions serve the authenticator (mint), the request handlers
(parse) and the tests (forge). Parsing is STRICT and canonical: exactly 43 characters of the URL-safe alphabet that decode to exactly
32 bytes and re-encode to the same text. Anything else -- a UUID from the legacy format, a padded or oversized value, a value with
non-canonical trailing bits -- is not a token and is refused before any database round trip.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import secrets
from typing import Optional

TOKEN_BYTES = 32
TOKEN_TEXT_LENGTH = 43  # ceil(32 * 8 / 6), unpadded


class MalformedToken(ValueError):
    """The presented value is not in the token format. Callers translate this into the one generic authentication refusal."""


def new_token() -> bytes:
    """A fresh 256-bit token from the operating system's CSPRNG."""
    return secrets.token_bytes(TOKEN_BYTES)


def encode_token(token: bytes) -> str:
    if len(token) != TOKEN_BYTES:
        raise MalformedToken("a token is exactly 32 bytes")
    return base64.urlsafe_b64encode(token).rstrip(b"=").decode("ascii")


def parse_token(text: Optional[str]) -> bytes:
    """The 32 raw bytes a presented cookie/bearer value stands for, or MalformedToken."""
    if not isinstance(text, str) or len(text) != TOKEN_TEXT_LENGTH or not text.isascii():
        raise MalformedToken("not a session token")
    try:
        raw = base64.urlsafe_b64decode(text + "=")
    except (binascii.Error, ValueError) as exc:
        raise MalformedToken("not a session token") from exc
    if len(raw) != TOKEN_BYTES or encode_token(raw) != text:
        raise MalformedToken("not a session token")
    return raw


def token_hash(token: bytes) -> bytes:
    """What the database stores: the SHA-256 of the raw token."""
    return hashlib.sha256(token).digest()
