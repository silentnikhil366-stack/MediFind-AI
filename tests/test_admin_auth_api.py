"""End-to-end security and functional tests for Admin Dual-Channel OTP, Forgot Password, Rate Limiting & JWT API."""

from pathlib import Path
import time

import pytest

from authentication.admin_auth import (
    authenticate_admin_with_otp,
    request_admin_otp,
    reset_admin_password_with_otp,
    setup_admin_account,
    verify_admin_jwt,
    verify_admin_otp,
)
from authentication.otp_service import get_otp_provider_status
from backend.admin_api import call_admin_api_inprocess, create_app
from database.db import fetch_all, fetch_one
from database.sample_data import seed_demo_data
from database.schema import init_db


@pytest.fixture()
def admin_db(tmp_path: Path, monkeypatch) -> str:
    """Create isolated DB with admin@medifind.ai and secret env vars for testing."""
    db_file = str(tmp_path / "admin_auth.db")
    monkeypatch.setenv("MEDIFIND_DB_PATH", db_file)
    monkeypatch.setenv("ADMIN_JWT_SECRET", "test_jwt_secret_for_automated_suite_123456")
    monkeypatch.setenv("ADMIN_OTP_SECRET", "test_otp_secret_for_automated_suite_123456")
    monkeypatch.setenv("ADMIN_SETUP_KEY", "setup_key_abc_987")
    monkeypatch.setenv("DEFAULT_ADMIN_EMAIL", "admin@medifind.ai")
    init_db(db_file)
    seed_demo_data(db_file)
    return db_file


def test_01_missing_credentials_reported_without_fake_otp(admin_db: str, monkeypatch):
    """Missing SMTP/SMS credentials never fake OTP delivery and explicitly name missing env vars."""
    for var in (
        "SMTP_HOST",
        "SMTP_USERNAME",
        "SMTP_PASSWORD",
        "SMTP_FROM_EMAIL",
        "TWILIO_ACCOUNT_SID",
        "TWILIO_AUTH_TOKEN",
        "TWILIO_FROM_NUMBER",
        "TWILIO_MESSAGING_SERVICE_SID",
    ):
        monkeypatch.delenv(var, raising=False)

    prov = get_otp_provider_status()
    assert not prov["email_configured"]
    assert not prov["sms_configured"]
    assert "SMTP_HOST" in prov["email_missing_vars"]
    assert "TWILIO_ACCOUNT_SID" in prov["sms_missing_vars"]

    ok, code, payload = request_admin_otp(
        phone="+91 9000000001",
        email="admin@medifind.ai",
        purpose="login",
        db_path=admin_db,
    )
    assert not ok and code == 503
    assert "SMTP_HOST" in payload["missing_env_vars"]
    assert "TWILIO_ACCOUNT_SID" in payload["missing_env_vars"]


def test_02_phone_email_validation_and_authorized_setup(admin_db: str):
    """Validate Indian +91 mobile numbers, emails, and authorized admin setup protection."""
    # Public setup without valid setup key must fail
    ok_unauth, msg_unauth, _ = setup_admin_account(
        "Rogue User", "rogue", "+91 9888877777", "rogue@medifind.ai", "Pass@123", "Pass@123", setup_key="wrong", db_path=admin_db
    )
    assert not ok_unauth and "Unauthorized" in msg_unauth

    # Authorized setup succeeds
    ok_ok, _, created = setup_admin_account(
        "Second Admin", "admin2", "+91 9888877777", "admin2@medifind.ai", "Pass@123", "Pass@123", setup_key="setup_key_abc_987", db_path=admin_db
    )
    assert ok_ok and created is not None and created["email"] == "admin2@medifind.ai"

    # Bad phone or email rejected
    ok_bad_ph, code_ph, _ = request_admin_otp("12345", "admin@medifind.ai", db_path=admin_db)
    assert not ok_bad_ph and code_ph == 400
    ok_bad_em, code_em, _ = request_admin_otp("+919000000001", "not-an-email", db_path=admin_db)
    assert not ok_bad_em and code_em == 400


def test_03_full_otp_lifecycle_expiry_attempts_cooldown_reuse_and_jwt_routes(admin_db: str, monkeypatch):
    """Verify real generated OTP delivery, plaintext hashing, expiry (5 min), cooldown (30s), attempt limit, reuse block, login & protected routes."""
    captured: dict[str, str] = {}

    def capture_sms(phone_e164: str, otp_code: str) -> None:
        captured["sms_to"] = phone_e164
        captured["sms_otp"] = otp_code

    def capture_email(recipient: str, subject: str, otp_code: str) -> None:
        captured["email_to"] = recipient
        captured["email_otp"] = otp_code

    t0 = 1_700_000_000

    # 1. Generate OTP with real capture hooks
    ok_gen, code_gen, gen_data = request_admin_otp(
        phone="+91 9000000001",
        email="admin@medifind.ai",
        purpose="login",
        now_epoch=t0,
        sms_transport=capture_sms,
        email_transport=capture_email,
        db_path=admin_db,
    )
    assert ok_gen and code_gen == 200
    assert captured["sms_to"] == "+919000000001"
    assert captured["email_to"] == "admin@medifind.ai"
    assert len(captured["sms_otp"]) == 6 and captured["sms_otp"] == captured["email_otp"]

    ch_id = gen_data["challenge_id"]

    # Never store plaintext OTP in DB or Activity Logs
    ch_row = fetch_one("SELECT * FROM Admin_OTP_Challenges WHERE challenge_id = ?", (ch_id,), db_path=admin_db)
    assert ch_row is not None and ch_row["otp_hash"] != captured["sms_otp"]
    logs = fetch_all("SELECT description FROM Activity_Logs", db_path=admin_db)
    assert all(captured["sms_otp"] not in row["description"] for row in logs)

    # 2. Resend within 30s cooldown blocked (429)
    ok_rsd, code_rsd, rsd_data = request_admin_otp(
        phone="+919000000001",
        email="admin@medifind.ai",
        now_epoch=t0 + 10,
        sms_transport=capture_sms,
        email_transport=capture_email,
        db_path=admin_db,
    )
    assert not ok_rsd and code_rsd == 429 and rsd_data["cooldown_remaining_seconds"] == 20

    # 3. Expired OTP (> 300s) rejected cleanly
    ok_exp, code_exp, exp_data = verify_admin_otp(ch_id, captured["sms_otp"], now_epoch=t0 + 305, db_path=admin_db)
    assert not ok_exp and code_exp == 400 and "expired" in exp_data["message"].lower()

    # 4. Request new OTP after cooldown (t0 + 31s) & verify invalid attempts limit
    ok_gen2, _, gen_data2 = request_admin_otp(
        phone="+919000000001",
        email="admin@medifind.ai",
        now_epoch=t0 + 31,
        sms_transport=capture_sms,
        email_transport=capture_email,
        db_path=admin_db,
    )
    assert ok_gen2
    ch_id2 = gen_data2["challenge_id"]
    real_otp2 = captured["sms_otp"]
    wrong_otp = "000000" if real_otp2 != "000000" else "999999"

    for i in range(5):
        ok_bad, code_bad, _ = verify_admin_otp(ch_id2, wrong_otp, now_epoch=t0 + 35 + i, db_path=admin_db)
        assert not ok_bad
        assert code_bad == (429 if i == 4 else 401)

    # Even valid OTP rejected once locked
    ok_locked, _, _ = verify_admin_otp(ch_id2, real_otp2, now_epoch=t0 + 45, db_path=admin_db)
    assert not ok_locked

    # 5. Request fresh OTP (#3 at t0 + 70s), verify cleanly, login via REST API, test protected routes & reuse guard
    ok_gen3, _, gen_data3 = request_admin_otp(
        phone="+919000000001",
        email="admin@medifind.ai",
        now_epoch=t0 + 70,
        sms_transport=capture_sms,
        email_transport=capture_email,
        db_path=admin_db,
    )
    assert ok_gen3
    ch_id3 = gen_data3["challenge_id"]
    real_otp3 = captured["sms_otp"]

    # Login before Verify OTP must fail
    ok_pre, code_pre, _ = authenticate_admin_with_otp(
        "+919000000001", "admin@medifind.ai", "Admin@123", ch_id3, now_epoch=t0 + 75, db_path=admin_db
    )
    assert not ok_pre and code_pre == 401

    ok_ver, code_ver, _ = verify_admin_otp(ch_id3, real_otp3, now_epoch=t0 + 80, db_path=admin_db)
    assert ok_ver and code_ver == 200

    ok_log, code_log, log_data = authenticate_admin_with_otp(
        "+919000000001", "admin@medifind.ai", "Admin@123", ch_id3, now_epoch=t0 + 85, db_path=admin_db
    )
    assert ok_log and code_log == 200 and log_data["token"]
    jwt_token = log_data["token"]

    # OTP reuse blocked after consumption
    ok_reuse_v, _, _ = verify_admin_otp(ch_id3, real_otp3, now_epoch=t0 + 90, db_path=admin_db)
    assert not ok_reuse_v
    ok_reuse_l, _, _ = authenticate_admin_with_otp(
        "+919000000001", "admin@medifind.ai", "Admin@123", ch_id3, now_epoch=t0 + 92, db_path=admin_db
    )
    assert not ok_reuse_l

    # Verify JWT & protected Starlette API routes
    ok_jwt, _, adm_user = verify_admin_jwt(jwt_token, now_epoch=t0 + 95, db_path=admin_db)
    assert ok_jwt and adm_user["role"] == "admin"

    monkeypatch.setattr(time, "time", lambda: t0 + 100)
    asgi_app = create_app()
    s_unauth, _, _ = call_admin_api_inprocess("GET", "/api/admin/overview", asgi_app=asgi_app)
    assert s_unauth == 401

    s_ok, _, ov_data = call_admin_api_inprocess(
        "GET", "/api/admin/overview", headers={"Authorization": f"Bearer {jwt_token}"}, asgi_app=asgi_app
    )
    assert s_ok == 200 and "metrics" in ov_data

    # Logout revokes JWT cleanly
    s_out, _, _ = call_admin_api_inprocess(
        "POST", "/api/admin/logout", headers={"Authorization": f"Bearer {jwt_token}"}, asgi_app=asgi_app
    )
    assert s_out == 200
    s_after_out, _, _ = call_admin_api_inprocess(
        "GET", "/api/admin/me", headers={"Authorization": f"Bearer {jwt_token}"}, asgi_app=asgi_app
    )
    assert s_after_out == 401


def test_04_forgot_password_otp_reset_and_sms_email_endpoints(admin_db: str, monkeypatch):
    """Verify Forgot Password OTP reset flow and dedicated SMS/Email OTP API routes."""
    captured: dict[str, str] = {}

    def fake_send_sms(phone_e164: str, otp_code: str, **kwargs):
        captured["sms"] = otp_code
        return True, "Sent via test SMS", []

    def fake_send_email(recipient_email: str, otp_code: str, **kwargs):
        captured["email"] = otp_code
        return True, "Sent via test Email", []

    monkeypatch.setattr("authentication.admin_auth.send_sms_otp", fake_send_sms)
    monkeypatch.setattr("authentication.admin_auth.send_email_otp", fake_send_email)

    asgi_app = create_app()

    # Dedicated SMS OTP API & Email OTP API
    s_sms, _, d_sms = call_admin_api_inprocess(
        "POST", "/api/admin/otp/sms", payload={"phone": "+91 9000000001", "email": "admin@medifind.ai"}, asgi_app=asgi_app
    )
    assert s_sms == 200 and d_sms["sms_delivered"]

    # Wait out cooldown cleanly via monkeypatched time.time for password reset request
    base_t = int(time.time()) + 40
    monkeypatch.setattr(time, "time", lambda: base_t)

    s_fp, _, d_fp = call_admin_api_inprocess(
        "POST",
        "/api/admin/forgot-password/request",
        payload={"phone": "+91 9000000001", "email": "admin@medifind.ai"},
        asgi_app=asgi_app,
    )
    assert s_fp == 200 and d_fp["email_delivered"] and d_fp["sms_delivered"]

    ok_rst, code_rst, _ = reset_admin_password_with_otp(
        phone="+919000000001",
        email="admin@medifind.ai",
        challenge_id=d_fp["challenge_id"],
        new_password="NewAdmin@456",
        confirm_password="NewAdmin@456",
        otp_code=captured["email"],
        now_epoch=base_t + 5,
        db_path=admin_db,
    )
    assert ok_rst and code_rst == 200

    # Verify old password rejected and new password works cleanly
    monkeypatch.setattr(time, "time", lambda: base_t + 40)
    _, _, d_login_otp = call_admin_api_inprocess(
        "POST", "/api/admin/otp/email", payload={"phone": "+91 9000000001", "email": "admin@medifind.ai"}, asgi_app=asgi_app
    )
    verify_admin_otp(d_login_otp["challenge_id"], captured["email"], now_epoch=base_t + 42, db_path=admin_db)

    ok_old, _, _ = authenticate_admin_with_otp(
        "+919000000001", "admin@medifind.ai", "Admin@123", d_login_otp["challenge_id"], now_epoch=base_t + 44, db_path=admin_db
    )
    assert not ok_old

    ok_new, _, d_new = authenticate_admin_with_otp(
        "+919000000001", "admin@medifind.ai", "NewAdmin@456", d_login_otp["challenge_id"], now_epoch=base_t + 46, db_path=admin_db
    )
    assert ok_new and d_new["token"]


def test_05_admin_registration_bcrypt_dual_otp_approval_and_invitations(admin_db: str, monkeypatch):
    """Verify Admin Sign Up: strong password policy, bcrypt hash, Email+Phone OTPs, Pending Approval -> Super-Admin Approve & Invitation Code."""
    from authentication.admin_auth import (
        authenticate_admin_by_email_with_otp,
        create_super_admin_invitation,
        register_admin_account,
        request_admin_login_otp_by_email,
        request_registration_otp,
        update_admin_approval_status,
        verify_registration_otp,
    )
    from utils.validators import evaluate_admin_password_strength

    captured: dict[str, str] = {}
    monkeypatch.setattr(
        "authentication.admin_auth.send_sms_otp",
        lambda phone_e164, otp_code, **kw: (captured.update({"phone": otp_code}) or True, "SMS ok", []),
    )
    monkeypatch.setattr(
        "authentication.admin_auth.send_email_otp",
        lambda recipient_email, otp_code, **kw: (captured.update({"email": otp_code}) or True, "Email ok", []),
    )

    # Weak password fails strength check
    assert evaluate_admin_password_strength("weak")["is_valid"] is False
    assert evaluate_admin_password_strength("Strong@2026")["is_valid"] is True

    # 1. Request & verify Email OTP + Phone (+91) OTP for uninvited registration
    ok_e, _, em_ch = request_registration_otp("email", "kavya.admin@medifind.ai", db_path=admin_db)
    ok_p, _, ph_ch = request_registration_otp("phone", "+91 9811122233", db_path=admin_db)
    assert ok_e and ok_p
    assert verify_registration_otp("email", em_ch["reg_otp_id"], "kavya.admin@medifind.ai", captured["email"], db_path=admin_db)[0]
    assert verify_registration_otp("phone", ph_ch["reg_otp_id"], "+91 9811122233", captured["phone"], db_path=admin_db)[0]

    # Weak password or mismatch rejected
    ok_weak, c_weak, _ = register_admin_account(
        "Dr. Kavya Nair", "ADM-2026-02", "+919811122233", "kavya.admin@medifind.ai",
        "weak12", "weak12", em_ch["reg_otp_id"], ph_ch["reg_otp_id"], db_path=admin_db,
    )
    assert not ok_weak and c_weak == 400

    # Valid strong password without invitation -> Pending Approval
    ok_reg, c_reg, reg_out = register_admin_account(
        "Dr. Kavya Nair", "ADM-2026-02", "+919811122233", "kavya.admin@medifind.ai",
        "Kavya@2026", "Kavya@2026", em_ch["reg_otp_id"], ph_ch["reg_otp_id"], db_path=admin_db,
    )
    assert ok_reg and c_reg == 201 and reg_out["approval_status"] == "Pending Approval"

    # Stored password uses bcrypt ($2b$/$2a$/$2y$), never plaintext
    adm_row = fetch_one("SELECT * FROM Admins WHERE admin_code = 'ADM-2026-02'", db_path=admin_db)
    assert adm_row is not None
    assert adm_row["password_hash"].startswith(("$2b$", "$2a$", "$2y$"))
    assert adm_row["password_hash"] != "Kavya@2026"
    assert adm_row["email_verified"] == 1 and adm_row["phone_verified"] == 1

    # Pending Admin blocked from requesting Sign-In OTP
    ok_pend, c_pend, _ = request_admin_login_otp_by_email("kavya.admin@medifind.ai", "Kavya@2026", db_path=admin_db)
    assert not ok_pend and c_pend == 403

    # Super-Admin approves ADM-2026-02 -> now Sign In OTP + Verify + Sign In succeeds!
    super_admin = fetch_one("SELECT * FROM Admins WHERE admin_code = 'ADM-001'", db_path=admin_db)
    super_admin["admin_role"] = super_admin["role"]
    super_admin["role"] = "admin"
    assert update_admin_approval_status(super_admin, adm_row["admin_id"], "Approved", db_path=admin_db)[0]

    ok_l_otp, _, l_ch = request_admin_login_otp_by_email("kavya.admin@medifind.ai", "Kavya@2026", db_path=admin_db)
    assert ok_l_otp
    assert verify_admin_otp(l_ch["challenge_id"], captured["email"], purpose="login", db_path=admin_db)[0]
    ok_sign, _, sign_data = authenticate_admin_by_email_with_otp(
        "kavya.admin@medifind.ai", "Kavya@2026", l_ch["challenge_id"], db_path=admin_db
    )
    assert ok_sign and sign_data["token"]

    # 2. Super-Admin Invitation Code -> instant approval upon registration
    ok_inv, _, inv_data = create_super_admin_invitation(super_admin, "rohan.admin@medifind.ai", db_path=admin_db)
    assert ok_inv and inv_data["invitation_code"].startswith("INV-")

    ok_e2, _, em_ch2 = request_registration_otp("email", "rohan.admin@medifind.ai", db_path=admin_db)
    ok_p2, _, ph_ch2 = request_registration_otp("phone", "+91 9822233344", db_path=admin_db)
    assert ok_e2 and ok_p2
    assert verify_registration_otp("email", em_ch2["reg_otp_id"], "rohan.admin@medifind.ai", captured["email"], db_path=admin_db)[0]
    assert verify_registration_otp("phone", ph_ch2["reg_otp_id"], "+91 9822233344", captured["phone"], db_path=admin_db)[0]

    ok_reg2, c_reg2, reg_out2 = register_admin_account(
        "Rohan Verma", "ADM-2026-03", "+91 9822233344", "rohan.admin@medifind.ai",
        "Rohan#2026", "Rohan#2026", em_ch2["reg_otp_id"], ph_ch2["reg_otp_id"],
        invitation_code=inv_data["invitation_code"], db_path=admin_db,
    )
    assert ok_reg2 and c_reg2 == 201 and reg_out2["approval_status"] == "Approved"


def test_06_email_forgot_password_bcrypt_update_and_api_routes(admin_db: str, monkeypatch):
    """Verify Forgot Password by Email ID via REST API updates bcrypt hash & blocks old password."""
    captured: dict[str, str] = {}
    monkeypatch.setattr(
        "authentication.admin_auth.send_sms_otp",
        lambda phone_e164, otp_code, **kw: (captured.update({"phone": otp_code}) or True, "SMS ok", []),
    )
    monkeypatch.setattr(
        "authentication.admin_auth.send_email_otp",
        lambda recipient_email, otp_code, **kw: (captured.update({"email": otp_code}) or True, "Email ok", []),
    )

    asgi_app = create_app()
    s1, _, d1 = call_admin_api_inprocess(
        "POST", "/api/admin/forgot-password/request", payload={"email": "admin@medifind.ai"}, asgi_app=asgi_app
    )
    assert s1 == 200 and d1["challenge_id"]

    s2, _, d2 = call_admin_api_inprocess(
        "POST",
        "/api/admin/forgot-password/reset",
        payload={
            "email": "admin@medifind.ai",
            "challenge_id": d1["challenge_id"],
            "otp": captured["email"],
            "new_password": "ResetPass@2026",
            "confirm_password": "ResetPass@2026",
        },
        asgi_app=asgi_app,
    )
    assert s2 == 200 and "updated" in d2["message"].lower()

    row = fetch_one("SELECT password_hash FROM Admins WHERE email = 'admin@medifind.ai'", db_path=admin_db)
    assert row is not None and row["password_hash"].startswith(("$2b$", "$2a$", "$2y$"))

    # Verify Login Send-OTP rejects old password & accepts new password after cooldown
    base_t = int(time.time()) + 40
    monkeypatch.setattr(time, "time", lambda: base_t)
    s_bad, _, _ = call_admin_api_inprocess(
        "POST", "/api/admin/login/send-otp", payload={"email": "admin@medifind.ai", "password": "Admin@123"}, asgi_app=asgi_app
    )
    assert s_bad == 401

    s_ok, _, d_ok = call_admin_api_inprocess(
        "POST", "/api/admin/login/send-otp", payload={"email": "admin@medifind.ai", "password": "ResetPass@2026"}, asgi_app=asgi_app
    )
    assert s_ok == 200 and d_ok["challenge_id"]
