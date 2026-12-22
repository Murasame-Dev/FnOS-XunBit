from __future__ import annotations

import hashlib
import hmac
import secrets

PREFIX = "pbkdf2_sha256"
ITERATIONS = 200_000


def is_hashed(value: str) -> bool:
    return value.startswith(PREFIX + "$")


def hash_secret(plain: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", plain.encode("utf-8"), salt.encode("utf-8"), ITERATIONS).hex()
    return f"{PREFIX}${ITERATIONS}${salt}${digest}"


def ensure_hashed(value: str) -> str:
    if not value or is_hashed(value):
        return value
    return hash_secret(value)


def verify_secret(plain: str, stored: str) -> bool:
    if not plain or not stored:
        return False
    if not is_hashed(stored):
        return hmac.compare_digest(plain, stored)
    try:
        _, iterations, salt, digest = stored.split("$", 3)
        check = hashlib.pbkdf2_hmac(
            "sha256",
            plain.encode("utf-8"),
            salt.encode("utf-8"),
            int(iterations),
        ).hex()
    except (TypeError, ValueError):
        return False
    return hmac.compare_digest(check, digest)


def new_api_key() -> str:
    return "qbt_" + secrets.token_hex(14)
