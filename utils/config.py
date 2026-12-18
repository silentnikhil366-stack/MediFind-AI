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
_LOADED_MTIMES: dict[Path, float] = {}
_DOTENV_OWNED_KEYS: set[str] = set()


def load_dotenv_file(env_path: Path = DOTENV_PATH) -> None:
    """Parse key=value pairs from .env into os.environ, reloading cleanly if .env changes on disk."""
    if not env_path.is_file():
        return
    resolved = env_path.resolve()
    mtime = resolved.stat().st_mtime
    if _LOADED_MTIMES.get(resolved) == mtime:
        return
    _LOADED_MTIMES[resolved] = mtime
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        clean_key = key.strip()
        clean_val = val.strip().strip('"').strip("'")
        if not clean_key:
            continue
        if clean_key in _DOTENV_OWNED_KEYS or clean_key not in os.environ or not os.environ[clean_key]:
            if clean_val:
                os.environ[clean_key] = clean_val
                _DOTENV_OWNED_KEYS.add(clean_key)
            elif clean_key in _DOTENV_OWNED_KEYS:
                os.environ.pop(clean_key, None)
                _DOTENV_OWNED_KEYS.discard(clean_key)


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
    """Return configured backend REST API base URL."""
    return get_env("ADMIN_API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")


def get_api_base_url() -> str:
    """Alias for centralized backend REST API base URL."""
    return get_admin_api_base_url()


def get_db_backend() -> str:
    """Return configured primary database engine ('mysql' or 'sqlite')."""
    val = (get_env("DB_BACKEND", "mysql") or "mysql").lower()
    return val if val in ("mysql", "sqlite") else "mysql"


def get_mysql_config() -> dict[str, object]:
    """Return centralized MySQL connection settings read from environment variables."""
    return {
        "host": get_env("MYSQL_HOST", "127.0.0.1") or "127.0.0.1",
        "port": get_env_int("MYSQL_PORT", 3306),
        "user": get_env("MYSQL_USER", "root") or "root",
        "password": get_env("MYSQL_PASSWORD", ""),
        "database": get_env("MYSQL_DATABASE", "medifind_ai") or "medifind_ai",
    }


def get_mysql_missing_vars() -> list[str]:
    """Return list of empty required MySQL configuration environment variables."""
    required = ["MYSQL_HOST", "MYSQL_USER", "MYSQL_DATABASE"]
    return [v for v in required if not get_env(v)]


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


def get_google_maps_api_key() -> str:
    """Return Google Maps API key from environment (empty string if not configured)."""
    return get_env("GOOGLE_MAPS_API_KEY", "")


def is_google_maps_configured() -> bool:
    """Return True only when a non-empty Google Maps API key is configured via environment."""
    return bool(get_google_maps_api_key())
