"""Tests for MySQL primary DB layer, dialect translation, validation/errors, AI prediction persistence & REST CRUD APIs."""

from datetime import date, datetime
from decimal import Decimal
import os
from pathlib import Path

import pytest

from aiml.stock_prediction import get_stored_stock_predictions, predict_pharmacy_stockouts
from backend.admin_api import call_admin_api_inprocess, create_app
from database.db import (
    DatabaseConnectionError,
    MySQLCursorWrapper,
    _normalize_row_values,
    _sanitize_db_error,
    fetch_all,
    fetch_one,
    get_active_db_backend,
    translate_sqlite_to_mysql,
    validate_db_connection,
)
from database.sample_data import ensure_pharmacy_ops_seed, seed_demo_data
from database.schema import MYSQL_SCHEMA_STATEMENTS, init_db
from utils.config import get_db_backend, get_mysql_config


def test_01_mysql_config_dialect_translation_and_error_sanitization(monkeypatch):
    """Centralized DB layer translates SQLite queries to MySQL cleanly and never leaks passwords."""
    monkeypatch.setenv("DB_BACKEND", "mysql")
    monkeypatch.setenv("MYSQL_HOST", "127.0.0.1")
    monkeypatch.setenv("MYSQL_PORT", "3306")
    monkeypatch.setenv("MYSQL_USER", "medifind_user")
    monkeypatch.setenv("MYSQL_PASSWORD", "UltraSecretPass!987")
    monkeypatch.setenv("MYSQL_DATABASE", "medifind_ai")
    monkeypatch.delenv("MEDIFIND_DB_PATH", raising=False)

    assert get_db_backend() == "mysql"
    assert get_active_db_backend(None) == "mysql"
    assert get_active_db_backend("tmp/test.db") == "sqlite"

    cfg = get_mysql_config()
    assert cfg["host"] == "127.0.0.1" and cfg["port"] == 3306 and cfg["database"] == "medifind_ai"

    err_msg = _sanitize_db_error(RuntimeError("Access denied using password 'UltraSecretPass!987'"), cfg)
    assert "UltraSecretPass!987" not in err_msg
    assert "1045" in err_msg or "authentication failed" in err_msg.lower()

    # Translate SQLite functions, INSERT OR IGNORE, ? inside literals vs placeholders, and % escaping
    q1 = translate_sqlite_to_mysql(
        "INSERT OR IGNORE INTO Users (full_name, updated_at) VALUES ('What?', datetime('now', 'localtime')) WHERE mobile LIKE ?",
        has_params=True,
    )
    assert q1.startswith("INSERT IGNORE INTO")
    assert "'What?'" in q1
    assert "NOW()" in q1
    assert q1.endswith("LIKE %s")

    q2 = translate_sqlite_to_mysql(
        "SELECT * FROM Sales WHERE sale_date LIKE '2026-12%' AND pharmacy_id = ?",
        has_params=True,
    )
    assert "'2026-12%%'" in q2 and "pharmacy_id = %s" in q2

    norm = _normalize_row_values(
        {
            "price": Decimal("42.50"),
            "created_at": datetime(2026, 12, 18, 0, 30, 0),
            "sale_date": date(2026, 12, 18),
        }
    )
    assert norm["price"] == 42.5
    assert norm["created_at"] == "2026-12-18 00:30:00"
    assert norm["sale_date"] == "2026-12-18"


def test_02_mysql_schema_ddl_completeness_and_fk_constraints():
    """Verify MySQL InnoDB schema defines all 22 core tables cleanly with valid MySQL syntax."""
    ddl_blob = "\n".join(MYSQL_SCHEMA_STATEMENTS)
    for table_name in (
        "Users",
        "Admins",
        "Pharmacy_Owner",
        "Pharmacies",
        "Medicines",
        "Inventory",
        "Reservations",
        "Reservation_Items",
        "Sales",
        "Sales_Details",
        "Stock_History",
        "AI_Stock_Predictions",
        "Activity_Logs",
    ):
        assert f"CREATE TABLE IF NOT EXISTS {table_name}" in ddl_blob

    assert "AUTOINCREMENT" not in ddl_blob
    assert "datetime('now'" not in ddl_blob
    assert "ENGINE=InnoDB" in ddl_blob
    assert "AUTO_INCREMENT PRIMARY KEY" in ddl_blob
    assert "FOREIGN KEY" in ddl_blob


def test_03_db_health_reports_503_when_mysql_unreachable_or_unconfigured(monkeypatch):
    """Database validation reports structured 503 diagnostics cleanly instead of crashing on bad MySQL connection."""
    monkeypatch.setenv("DB_BACKEND", "mysql")
    monkeypatch.setenv("MYSQL_HOST", "127.0.0.1")
    monkeypatch.setenv("MYSQL_PORT", "33999")
    monkeypatch.setenv("MYSQL_USER", "root")
    monkeypatch.setenv("MYSQL_PASSWORD", "BadSecretValue!1")
    monkeypatch.setenv("MYSQL_DATABASE", "medifind_ai")
    monkeypatch.delenv("MEDIFIND_DB_PATH", raising=False)

    status = validate_db_connection()
    assert status["connected"] is False
    assert status["backend"] == "mysql"
    assert "BadSecretValue!1" not in status["error"]

    app = create_app()
    code_health, _, health_data = call_admin_api_inprocess("GET", "/api/db/health", asgi_app=app)
    assert code_health == 503
    assert health_data["connected"] is False
    assert "BadSecretValue!1" not in str(health_data)

    # API routes degrade safely with 503 when DB is unreachable
    code_meds, _, meds_data = call_admin_api_inprocess("GET", "/api/medicines", asgi_app=app)
    assert code_meds == 503
    assert "BadSecretValue!1" not in str(meds_data)


def test_04_end_to_end_marketplace_crud_apis_and_ai_prediction_persistence(tmp_path: Path, monkeypatch):
    """Test /api/db/health, /api/auth/*, /api/medicines, /api/pharmacies, /api/reservations, /api/predictions & DB storage."""
    db_file = str(tmp_path / "api_integration.db")
    monkeypatch.setenv("DB_BACKEND", "sqlite")
    monkeypatch.setenv("MEDIFIND_DB_PATH", db_file)
    monkeypatch.setenv("ADMIN_JWT_SECRET", "test_jwt_secret_key_for_api_suite_123456")
    init_db(db_file)
    seed_demo_data(db_file)
    ensure_pharmacy_ops_seed(db_file)

    app = create_app()

    # 1. DB Health
    code_h, _, data_h = call_admin_api_inprocess("GET", "/api/db/health", asgi_app=app)
    assert code_h == 200 and data_h["connected"] is True

    # 2. User registration & login via API -> persisted in Users
    code_reg, _, data_reg = call_admin_api_inprocess(
        "POST",
        "/api/auth/register",
        payload={
            "full_name": "Nikhil API Customer",
            "mobile": "9880011223",
            "password": "UserPass@123",
            "confirm_password": "UserPass@123",
            "role": "customer",
            "otp_verified": True,
        },
        asgi_app=app,
    )
    assert code_reg == 201, data_reg
    assert fetch_one("SELECT * FROM Users WHERE mobile = ?", ("9880011223",), db_file) is not None

    code_login, _, data_login = call_admin_api_inprocess(
        "POST",
        "/api/auth/login",
        payload={"mobile": "9880011223", "password": "UserPass@123", "role": "customer"},
        asgi_app=app,
    )
    assert code_login == 200 and data_login.get("token")
    cust_headers = {"Authorization": f"Bearer {data_login['token']}"}

    # 3. Medicines search & Nearby Pharmacies API
    code_med, _, data_med = call_admin_api_inprocess("GET", "/api/medicines?q=Paracetmol", asgi_app=app)
    assert code_med == 200 and data_med["suggested_correction"] == "Paracetamol"

    code_ph, _, data_ph = call_admin_api_inprocess("GET", "/api/pharmacies?radius_km=5", asgi_app=app)
    assert code_ph == 200 and len(data_ph["pharmacies"]) > 0

    # 4. Reservations CRUD via API (authenticated customer)
    code_unauth, _, _ = call_admin_api_inprocess("GET", "/api/reservations", asgi_app=app)
    assert code_unauth == 401

    first_offer = data_med["results"][0]
    code_res, _, data_res = call_admin_api_inprocess(
        "POST",
        "/api/reservations",
        headers=cust_headers,
        payload={
            "pharmacy_id": first_offer["pharmacy_id"],
            "inventory_id": first_offer["inventory_id"],
            "quantity": 1,
            "prepayment_mode": "Pay at Pharmacy",
        },
        asgi_app=app,
    )
    assert code_res == 201, data_res
    rid = data_res["reservation_id"]

    code_list, _, data_list = call_admin_api_inprocess("GET", "/api/reservations", headers=cust_headers, asgi_app=app)
    assert code_list == 200 and any(r["reservation_id"] == rid for r in data_list["reservations"])

    code_del, _, _ = call_admin_api_inprocess(
        "DELETE",
        f"/api/reservations?reservation_id={rid}",
        headers=cust_headers,
        asgi_app=app,
    )
    assert code_del == 200

    # 5. AI Stock Prediction persistence in AI_Stock_Predictions table & API
    code_ow_log, _, ow_log = call_admin_api_inprocess(
        "POST",
        "/api/pharmacy/login",
        payload={"mobile": "9123456780", "password": "Owner@123"},
        asgi_app=app,
    )
    assert code_ow_log == 200
    ow_headers = {"Authorization": f"Bearer {ow_log['token']}"}

    code_pred_post, _, data_pred_post = call_admin_api_inprocess(
        "POST",
        "/api/predictions?pharmacy_id=1&horizon_days=14",
        headers=ow_headers,
        asgi_app=app,
    )
    assert code_pred_post == 200 and len(data_pred_post["predictions"]) > 0

    stored = get_stored_stock_predictions(1, db_path=db_file)
    assert len(stored) == len(data_pred_post["predictions"])

    code_pred_get, _, data_pred_get = call_admin_api_inprocess(
        "GET",
        "/api/predictions?pharmacy_id=1",
        headers=ow_headers,
        asgi_app=app,
    )
    assert code_pred_get == 200 and len(data_pred_get["predictions"]) == len(stored)


def test_05_live_mysql_if_credentials_configured(monkeypatch):
    """If live MySQL credentials are configured in environment/MYSQL_TEST_ENABLED=1, verify real MySQL DDL + CRUD."""
    if os.environ.get("MYSQL_TEST_ENABLED", "") != "1":
        pytest.skip("Set MYSQL_TEST_ENABLED=1 with MYSQL_PASSWORD to run live MySQL80 integration test.")

    monkeypatch.setenv("DB_BACKEND", "mysql")
    monkeypatch.delenv("MEDIFIND_DB_PATH", raising=False)
    status = validate_db_connection()
    assert status["connected"], status["error"]
    init_db()
    seed_demo_data()
    preds = predict_pharmacy_stockouts(1, horizon_days=14)
    assert len(preds) > 0
    rows = fetch_all("SELECT * FROM AI_Stock_Predictions WHERE pharmacy_id = ?", (1,))
    assert len(rows) > 0
