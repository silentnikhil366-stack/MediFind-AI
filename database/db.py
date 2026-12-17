"""SQLite connection and transaction management for MediFind AI."""

from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
from typing import Any, Iterator, Optional, Sequence

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = BASE_DIR / "data" / "medifind.db"


def get_db_path(db_path: Optional[str | Path] = None) -> Path:
    """Resolve the active SQLite database path."""
    env_path = os.environ.get("MEDIFIND_DB_PATH")
    target = Path(db_path) if db_path is not None else Path(env_path) if env_path else DEFAULT_DB_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def get_connection(db_path: Optional[str | Path] = None) -> sqlite3.Connection:
    """Create a configured SQLite connection with foreign keys enabled."""
    conn = sqlite3.connect(str(get_db_path(db_path)), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


@contextmanager
def transaction(db_path: Optional[str | Path] = None) -> Iterator[sqlite3.Connection]:
    """Provide an atomic IMMEDIATE transaction context manager."""
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE;")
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
