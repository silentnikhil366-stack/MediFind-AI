"""Centralized database connection, MySQL/SQLite management, validation & transactions."""

from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
import os
from pathlib import Path
import re
import sqlite3
import time
from typing import Any, Iterator, Optional, Sequence

import pymysql
from pymysql.cursors import DictCursor

from utils.config import get_db_backend, get_mysql_config, get_mysql_missing_vars

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = (BASE_DIR / "data" / "medifind.db").resolve()
_VERIFIED_MYSQL_DBS: set[tuple[str, int, str, str]] = set()


class DatabaseConnectionError(RuntimeError):
    """Raised when the configured database cannot be reached or authenticated (never exposes secrets)."""


def _sanitize_db_error(exc: Exception, cfg: dict[str, Any]) -> str:
    """Format an actionable, secret-free database error diagnostic."""
    raw = str(exc or "Database connection failed.")
    pwd = str(cfg.get("password") or "")
    if pwd:
        raw = raw.replace(pwd, "[REDACTED]")
    low = raw.lower()
    host = cfg.get("host", "127.0.0.1")
    port = cfg.get("port", 3306)
    user = cfg.get("user", "root")
    dbname = cfg.get("database", "medifind_ai")
    if "access denied" in low or "1045" in low:
        return (
            f"MySQL authentication failed for user '{user}' at {host}:{port}. "
            "Configure MYSQL_USER and MYSQL_PASSWORD in .env."
        )
    if "can't connect" in low or "2003" in low or "refused" in low or "timed out" in low:
        return f"Unable to reach MySQL server at {host}:{port}. Verify MySQL service is running."
    if "unknown database" in low or "1049" in low:
        return f"MySQL database '{dbname}' does not exist and could not be created automatically."
    return f"MySQL error ({host}:{port}/{dbname}): {raw}"


def get_db_path(db_path: Optional[str | Path] = None) -> Path:
    """Resolve the active SQLite database file path."""
    env_path = os.environ.get("MEDIFIND_DB_PATH")
    target = Path(db_path) if db_path is not None else Path(env_path) if env_path else DEFAULT_DB_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def get_active_db_backend(db_path: Optional[str | Path] = None) -> str:
    """Determine whether the current call targets MySQL (primary) or SQLite (explicit test path / fallback)."""
    if db_path is not None:
        return "sqlite"
    env_db = os.environ.get("MEDIFIND_DB_PATH", "").strip()
    if env_db:
        try:
            if Path(env_db).resolve() != DEFAULT_DB_PATH:
                return "sqlite"
        except OSError:
            return "sqlite"
    return get_db_backend()


def _normalize_row_values(row: dict[str, Any]) -> dict[str, Any]:
    """Convert MySQL Decimal/datetime/date objects into JSON-serializable standard Python types."""
    out: dict[str, Any] = {}
    for k, v in row.items():
        if isinstance(v, Decimal):
            out[k] = float(v)
        elif isinstance(v, datetime):
            out[k] = v.strftime("%Y-%m-%d %H:%M:%S")
        elif isinstance(v, date):
            out[k] = v.strftime("%Y-%m-%d")
        else:
            out[k] = v
    return out


def translate_sqlite_to_mysql(query: str, has_params: bool = False) -> str:
    """Translate portable SQLite queries and `?` placeholders cleanly into MySQL 8 SQL."""
    sql = query.strip()

    # Translate SQLite date/time functions
    sql = re.sub(
        r"datetime\(\s*'now'\s*,\s*'([+-]?\d+)\s+(hour|hours|day|days|minute|minutes)'\s*,\s*'localtime'\s*\)",
        lambda m: (
            f"DATE_ADD(NOW(), INTERVAL {m.group(1)} {m.group(2).rstrip('s').upper()})"
            if not m.group(1).startswith("-")
            else f"DATE_SUB(NOW(), INTERVAL {m.group(1).lstrip('-')} {m.group(2).rstrip('s').upper()})"
        ),
        sql,
        flags=re.IGNORECASE,
    )
    sql = re.sub(r"datetime\(\s*'now'\s*,\s*'localtime'\s*\)", "NOW()", sql, flags=re.IGNORECASE)
    sql = re.sub(r"date\(\s*'now'\s*,\s*'localtime'\s*\)", "CURDATE()", sql, flags=re.IGNORECASE)
    sql = re.sub(r"\bINSERT\s+OR\s+IGNORE\s+INTO\b", "INSERT IGNORE INTO", sql, flags=re.IGNORECASE)

    # Convert `?` placeholders outside single quotes to `%s`, escaping literal `%` when params exist
    out_chars: list[str] = []
    in_sq = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            out_chars.append(ch)
            if in_sq and i + 1 < n and sql[i + 1] == "'":
                out_chars.append("'")
                i += 2
                continue
            in_sq = not in_sq
        elif ch == "?" and not in_sq:
            out_chars.append("%s")
        elif ch == "%" and has_params:
            out_chars.append("%%")
        else:
            out_chars.append(ch)
        i += 1
    return "".join(out_chars)


class MySQLCursorWrapper:
    """sqlite3.Cursor-compatible wrapper over PyMySQL DictCursor."""

    def __init__(self, cursor: DictCursor) -> None:
        self._cursor = cursor

    @property
    def lastrowid(self) -> int:
        return int(self._cursor.lastrowid or 0)

    @property
    def rowcount(self) -> int:
        return int(self._cursor.rowcount or 0)

    def fetchone(self) -> Optional[dict[str, Any]]:
        row = self._cursor.fetchone()
        return _normalize_row_values(dict(row)) if row is not None else None

    def fetchall(self) -> list[dict[str, Any]]:
        rows = self._cursor.fetchall()
        return [_normalize_row_values(dict(r)) for r in rows]


class MySQLConnectionWrapper:
    """sqlite3.Connection-compatible wrapper around a PyMySQL connection."""

    def __init__(self, raw_conn: pymysql.connections.Connection) -> None:
        self._conn = raw_conn
        self.backend = "mysql"

    def execute(self, query: str, params: Sequence[Any] = ()) -> MySQLCursorWrapper:
        has_params = bool(params)
        mysql_sql = translate_sqlite_to_mysql(query, has_params=has_params)
        cur = self._conn.cursor()
        if has_params:
            cur.execute(mysql_sql, tuple(params))
        else:
            cur.execute(mysql_sql)
        return MySQLCursorWrapper(cur)

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()


def _ensure_mysql_database_exists(cfg: dict[str, Any]) -> None:
    """Ensure target MySQL schema exists without dropping existing data."""
    key = (str(cfg["host"]), int(cfg["port"]), str(cfg["user"]), str(cfg["database"]))
    if key in _VERIFIED_MYSQL_DBS:
        return
    try:
        conn = pymysql.connect(
            host=str(cfg["host"]),
            port=int(cfg["port"]),
            user=str(cfg["user"]),
            password=str(cfg["password"]),
            charset="utf8mb4",
            autocommit=True,
            connect_timeout=8,
        )
        try:
            safe_db = re.sub(r"[^A-Za-z0-9_]", "", str(cfg["database"])) or "medifind_ai"
            with conn.cursor() as cur:
                cur.execute(
                    f"CREATE DATABASE IF NOT EXISTS `{safe_db}` "
                    "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
                )
            _VERIFIED_MYSQL_DBS.add(key)
        finally:
            conn.close()
    except pymysql.MySQLError as exc:
        raise DatabaseConnectionError(_sanitize_db_error(exc, cfg)) from exc


def get_mysql_connection() -> MySQLConnectionWrapper:
    """Open an authenticated PyMySQL connection using centralized environment variables."""
    missing = get_mysql_missing_vars()
    if missing:
        raise DatabaseConnectionError(f"Missing required MySQL environment variable(s): {', '.join(missing)}.")
    cfg = get_mysql_config()
    if str(cfg.get("password") or "").strip().upper() in ("YOUR_MYSQL_PASSWORD", "YOUR_PASSWORD", "<MYSQL_PASSWORD>"):
        raise DatabaseConnectionError(
            "MYSQL_PASSWORD in .env still contains the example placeholder text. "
            "Open .env and replace it with your real MySQL root password."
        )
    _ensure_mysql_database_exists(cfg)
    safe_db = re.sub(r"[^A-Za-z0-9_]", "", str(cfg["database"])) or "medifind_ai"
    try:
        raw_conn = pymysql.connect(
            host=str(cfg["host"]),
            port=int(cfg["port"]),
            user=str(cfg["user"]),
            password=str(cfg["password"]),
            database=safe_db,
            charset="utf8mb4",
            cursorclass=DictCursor,
            autocommit=False,
            connect_timeout=8,
            read_timeout=20,
            write_timeout=20,
        )
        raw_conn.ping(reconnect=False)
        return MySQLConnectionWrapper(raw_conn)
    except pymysql.MySQLError as exc:
        raise DatabaseConnectionError(_sanitize_db_error(exc, cfg)) from exc


def get_connection(db_path: Optional[str | Path] = None) -> Any:
    """Create a configured database connection (MySQL primary, or SQLite for test/explicit path)."""
    if get_active_db_backend(db_path) == "mysql":
        return get_mysql_connection()

    conn = sqlite3.connect(str(get_db_path(db_path)), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def validate_db_connection(db_path: Optional[str | Path] = None) -> dict[str, Any]:
    """Validate active database connectivity and return non-secret health diagnostics."""
    t0 = time.perf_counter()
    backend = get_active_db_backend(db_path)
    if backend == "sqlite":
        target = get_db_path(db_path)
        try:
            conn = get_connection(db_path)
            try:
                conn.execute("SELECT 1").fetchone()
            finally:
                conn.close()
            return {
                "connected": True,
                "backend": "sqlite",
                "database": str(target),
                "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
                "missing_vars": [],
                "error": "",
            }
        except Exception as exc:
            return {
                "connected": False,
                "backend": "sqlite",
                "database": str(target),
                "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
                "missing_vars": [],
                "error": str(exc),
            }

    cfg = get_mysql_config()
    missing = get_mysql_missing_vars()
    if missing:
        return {
            "connected": False,
            "backend": "mysql",
            "host": cfg["host"],
            "port": cfg["port"],
            "user": cfg["user"],
            "database": cfg["database"],
            "latency_ms": 0.0,
            "missing_vars": missing,
            "error": f"Missing required MySQL configuration: {', '.join(missing)}.",
        }
    try:
        conn = get_mysql_connection()
        try:
            conn.execute("SELECT 1 AS ok").fetchone()
        finally:
            conn.close()
        return {
            "connected": True,
            "backend": "mysql",
            "host": cfg["host"],
            "port": cfg["port"],
            "user": cfg["user"],
            "database": cfg["database"],
            "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
            "missing_vars": [],
            "error": "",
        }
    except DatabaseConnectionError as exc:
        return {
            "connected": False,
            "backend": "mysql",
            "host": cfg["host"],
            "port": cfg["port"],
            "user": cfg["user"],
            "database": cfg["database"],
            "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
            "missing_vars": [],
            "error": str(exc),
        }


@contextmanager
def transaction(db_path: Optional[str | Path] = None) -> Iterator[Any]:
    """Provide an atomic transaction context manager across MySQL and SQLite."""
    backend = get_active_db_backend(db_path)
    conn = get_connection(db_path)
    try:
        if backend == "sqlite":
            conn.execute("BEGIN IMMEDIATE;")
        else:
            conn._conn.begin()
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def fetch_all(
    query: str,
    params: Sequence[Any] = (),
    db_path: Optional[str | Path] = None,
) -> list[dict[str, Any]]:
    """Execute a SELECT query and return all rows as dictionaries."""
    conn = get_connection(db_path)
    try:
        rows = conn.execute(query, params).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def fetch_one(
    query: str,
    params: Sequence[Any] = (),
    db_path: Optional[str | Path] = None,
) -> Optional[dict[str, Any]]:
    """Execute a SELECT query and return a single row as a dictionary or None."""
    conn = get_connection(db_path)
    try:
        row = conn.execute(query, params).fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


def execute_query(
    query: str,
    params: Sequence[Any] = (),
    db_path: Optional[str | Path] = None,
) -> int:
    """Execute a write statement inside an atomic transaction and return lastrowid."""
    with transaction(db_path) as conn:
        cursor = conn.execute(query, params)
        return int(cursor.lastrowid or 0)
