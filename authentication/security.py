"""Password hashing, demo OTP generation, and RBAC session guards."""

import hashlib
import hmac
import os
import secrets
from typing import Any, Optional

import bcrypt

PBKDF2_ITERATIONS = 200_000


def hash_password_bcrypt(password: str, rounds: int = 12) -> str:
    """Hash a plaintext password using bcrypt with a fresh per-password salt."""
    salt = bcrypt.gensalt(rounds=rounds)
    return bcrypt.hashpw(password.encode("utf-8"), salt).decode("utf-8")


def hash_password(password: str) -> str:
    """Hash a plaintext password securely using bcrypt."""
    return hash_password_bcrypt(password)


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against bcrypt ($2a$/$2b$/$2y$) or legacy PBKDF2-SHA256 hashes."""
    if not password or not stored_hash:
        return False
    if stored_hash.startswith(("$2a$", "$2b$", "$2y$")):
        try:
            return bcrypt.checkpw(password.encode("utf-8"), stored_hash.encode("utf-8"))
        except (ValueError, TypeError):
            return False
    try:
        scheme, iterations_str, salt, expected_digest = stored_hash.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iterations_str)
        actual_digest = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            bytes.fromhex(salt),
            iterations,
        ).hex()
        return hmac.compare_digest(actual_digest, expected_digest)
    except (ValueError, TypeError):
        return False


def generate_demo_otp() -> str:
    """Generate a 6-digit numeric DEMO OTP for local development verification."""
    return f"{secrets.randbelow(900000) + 100000}"


def check_role_access(session_user: Optional[dict[str, Any]], allowed_roles: tuple[str, ...]) -> bool:
    """Return True if an active authenticated user holds one of allowed_roles."""
    if not session_user:
        return False
    if not session_user.get("is_active", 1):
        return False
    return session_user.get("role") in allowed_roles


def sanitize_user_for_display(user_row: dict[str, Any]) -> dict[str, Any]:
    """Strip sensitive credential fields before passing user records to UI or admins."""
    forbidden_keys = {"password_hash", "password", "otp", "demo_otp"}
    return {k: v for k, v in user_row.items() if k not in forbidden_keys}
