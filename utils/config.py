"""Environment variable configuration loader for MediFind AI backend & security services."""

import os
from pathlib import Path
import secrets

BASE_DIR = Path(__file__).resolve().parent.parent
DOTENV_PATH = BASE_DIR / ".env"

# Ephemeral runtime fallback keys ONLY if env secrets are unset during local development.
# Never hardcode production keys; configure ADMIN_JWT_SECRET and ADMIN_OTP_SECRET in .env.
_EPHEMERAL_JWT_SECRET = secrets.token_hex(32)
_EPHEMERAL_OTP_SECRET = secrets.token_hex(32)


def load_dotenv_file(env_path: Path = DOTENV_PATH) -> None:
    """Parse key=value pairs from .env into os.environ without overriding explicit process env."""
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        clean_key = key.strip()
        clean_val = val.strip().strip('"').strip("'")
        if clean_key and clean_key not in os.environ:
            os.environ[clean_key] = clean_val


load_dotenv_file()


def get_env(name: str, default: str = "") -> str:
    """Read trimmed environment variable safely."""
    load_dotenv_file()
    return os.environ.get(name, default).strip()


def get_env_int(name: str, default: int) -> int:
    """Read integer environment variable with fallback."""
    val = get_env(name, "")
    if not val:
        return default
    try:
        return int(val)
    except ValueError:
        return default


def get_env_bool(name: str, default: bool = False) -> bool:
    """Parse boolean environment variable ('true', '1', 'yes')."""
    val = get_env(name, "")
    if not val:
        return default
    return val.lower() in {"1", "true", "yes", "on"}


def get_admin_api_base_url() -> str:
    """Return configured backend Admin API base URL."""
    return get_env("ADMIN_API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")


def get_cors_origins() -> list[str]:
    """Return list of permitted CORS origins for API responses."""
    raw = get_env("ADMIN_CORS_ORIGINS", "http://localhost:8501,http://127.0.0.1:8501")
    return [origin.strip().rstrip("/") for origin in raw.split(",") if origin.strip()]


def get_jwt_secret() -> str:
    """Return JWT signing secret from environment (or ephemeral dev-only token)."""
    return get_env("ADMIN_JWT_SECRET") or _EPHEMERAL_JWT_SECRET


def get_otp_secret() -> str:
    """Return OTP HMAC secret from environment (or ephemeral dev-only token)."""
    return get_env("ADMIN_OTP_SECRET") or _EPHEMERAL_OTP_SECRET
