"""Shared pytest fixtures isolating unit tests cleanly without touching production MySQL data."""

from pathlib import Path
import pytest


@pytest.fixture(autouse=True)
def _isolate_test_db_backend(monkeypatch, request, tmp_path: Path):
    """Default unit/UI tests to isolated SQLite and in-process ASGI unless testing live MySQL."""
    if "live_mysql" not in request.node.name.lower():
        monkeypatch.setenv("DB_BACKEND", "sqlite")
        monkeypatch.setenv("ADMIN_API_BASE_URL", "http://127.0.0.1:59999")
        if "test_01_missing_credentials" in request.node.name:
            monkeypatch.setenv("SMS_PROVIDER", "twilio")
        if "test_unified_home_search" in request.node.name:
            test_db = str(tmp_path / "unified_home.db")
            monkeypatch.setenv("MEDIFIND_DB_PATH", test_db)
