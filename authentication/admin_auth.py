"""Complete Admin OTP Authentication, Forgot Password, Provisioning, Rate Limiting, and JWT Sessions."""

import base64
import hashlib
import hmac
import json
from pathlib import Path
import secrets
import time
from typing import Any, Callable, Optional, Tuple

from authentication.otp_service import (
    generate_secure_otp,
    hash_otp,
    send_email_otp,
    send_sms_otp,
    verify_otp_hash,
)
from authentication.security import hash_password, hash_password_bcrypt, sanitize_user_for_display, verify_password
from database.db import fetch_all, fetch_one, transaction
from utils.config import get_env, get_env_bool, get_env_int, get_jwt_secret
from utils.helpers import log_activity
from utils.validators import (
    validate_admin_code,
    validate_admin_password,
    validate_email,
    validate_indian_phone_with_country,
    validate_name,
    validate_otp_code,
    validate_password,
)


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def create_admin_jwt(admin_user: dict[str, Any], jti: str, expires_epoch: int, issued_epoch: Optional[int] = None) -> str:
    """Sign an RFC 7519 HS256 JWT token for an authenticated administrator."""
    now_ep = int(issued_epoch if issued_epoch is not None else time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": str(admin_user["admin_id"]),
        "jti": jti,
        "role": "admin",
        "admin_role": admin_user.get("role", "admin"),
        "admin_code": admin_user.get("admin_code", ""),
        "username": admin_user["username"],
        "email": admin_user.get("email", ""),
        "phone": admin_user.get("mobile", ""),
        "iat": now_ep,
        "exp": int(expires_epoch),
    }
    head_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    pay_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{head_b64}.{pay_b64}".encode("ascii")
    sig = hmac.new(get_jwt_secret().encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{head_b64}.{pay_b64}.{_b64url_encode(sig)}"


def verify_admin_jwt(
    token: str,
    now_epoch: Optional[int] = None,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, str, Optional[dict[str, Any]]]:
    """Verify HS256 JWT signature, expiry, non-revoked Admin_Sessions entry, and active Admin role."""
    if not token or token.count(".") != 2:
        return False, "Missing or malformed authentication token.", None
    try:
        head_b64, pay_b64, sig_b64 = token.split(".", 2)
        signing_input = f"{head_b64}.{pay_b64}".encode("ascii")
        expected_sig = hmac.new(get_jwt_secret().encode("utf-8"), signing_input, hashlib.sha256).digest()
        actual_sig = _b64url_decode(sig_b64)
        if not hmac.compare_digest(actual_sig, expected_sig):
            return False, "Invalid JWT signature.", None
        payload = json.loads(_b64url_decode(pay_b64).decode("utf-8"))
    except Exception:
        return False, "Malformed authentication token.", None

    if payload.get("role") != "admin":
        return False, "Forbidden: administrator role required.", None

    now_ep = int(now_epoch if now_epoch is not None else time.time())
    if int(payload.get("exp", 0)) <= now_ep:
        return False, "Session expired. Please sign in again.", None

    jti = str(payload.get("jti", ""))
    sess = fetch_one("SELECT * FROM Admin_Sessions WHERE jti = ?", (jti,), db_path=db_path)
    if sess is None or sess["is_revoked"] or int(sess["expires_epoch"]) <= now_ep:
        return False, "Admin session has been revoked or expired.", None

    admin_id = int(payload.get("sub", 0))
    admin_row = fetch_one("SELECT * FROM Admins WHERE admin_id = ?", (admin_id,), db_path=db_path)
    if admin_row is None or not admin_row["is_active"]:
        return False, "Administrator account is inactive.", None
    if admin_row.get("approval_status", "Approved") != "Approved":
        return False, "Administrator account is pending super-admin approval.", None

    sanitized = sanitize_user_for_display(admin_row)
    sanitized["admin_role"] = admin_row.get("role", "admin")
    sanitized["role"] = "admin"
    sanitized["user_id"] = admin_row["admin_id"]
    return True, "Authenticated.", sanitized


def revoke_admin_jwt(token: str, db_path: Optional[str | Path] = None) -> bool:
    """Revoke an active Admin JWT session in Admin_Sessions."""
    if not token or token.count(".") != 2:
        return False
    try:
        _, pay_b64, _ = token.split(".", 2)
        payload = json.loads(_b64url_decode(pay_b64).decode("utf-8"))
        jti = str(payload.get("jti", ""))
    except Exception:
        return False
    if not jti:
        return False
    with transaction(db_path) as conn:
        cur = conn.execute(
            """
            UPDATE Admin_Sessions
            SET is_revoked = 1, revoked_at = datetime('now', 'localtime')
            WHERE jti = ? AND is_revoked = 0
            """,
            (jti,),
        )
        return cur.rowcount > 0


def _check_rate_limit(
    bucket_key: str,
    max_requests: int,
    window_seconds: int,
    now_ep: int,
    record_attempt: bool = True,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, int]:
    """Enforce sliding-window rate limit stored in SQLite Auth_Rate_Limits."""
    cutoff = now_ep - window_seconds
    with transaction(db_path) as conn:
        conn.execute("DELETE FROM Auth_Rate_Limits WHERE created_epoch < ?", (cutoff,))
        row = conn.execute(
            "SELECT COUNT(*) AS cnt, MIN(created_epoch) AS oldest FROM Auth_Rate_Limits WHERE bucket_key = ? AND created_epoch >= ?",
            (bucket_key, cutoff),
        ).fetchone()
        cnt = int(row["cnt"] or 0) if row else 0
        oldest = int(row["oldest"] or now_ep) if row else now_ep
        if cnt >= max_requests:
            wait_sec = max(1, (oldest + window_seconds) - now_ep)
            return False, wait_sec
        if record_attempt:
            conn.execute(
                "INSERT INTO Auth_Rate_Limits (bucket_key, created_epoch) VALUES (?, ?)",
                (bucket_key, now_ep),
            )
    return True, 0


def _find_authorized_admin(phone_10: str, email: str, db_path: Optional[str | Path] = None) -> Optional[dict[str, Any]]:
    """Lookup active Admin matching both registered 10-digit Indian mobile and email ID."""
    return fetch_one(
        """
        SELECT * FROM Admins
        WHERE mobile = ? AND LOWER(email) = LOWER(?) AND is_active = 1 AND approval_status = 'Approved'
        LIMIT 1
        """,
        (phone_10, email),
        db_path=db_path,
    )


def setup_admin_account(
    full_name: str,
    username: str,
    phone: str,
    email: str,
    password: str,
    confirm_password: str,
    setup_key: str = "",
    actor_admin: Optional[dict[str, Any]] = None,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, str, Optional[dict[str, Any]]]:
    """Provision an authorized Administrator account via ADMIN_SETUP_KEY or existing active Admin."""
    configured_setup_key = get_env("ADMIN_SETUP_KEY")
    authorized_by_admin = bool(actor_admin and actor_admin.get("role") == "admin" and actor_admin.get("is_active", 1))
    authorized_by_key = bool(configured_setup_key and setup_key and hmac.compare_digest(setup_key, configured_setup_key))

    if not (authorized_by_admin or authorized_by_key):
        return False, "Unauthorized: valid ADMIN_SETUP_KEY or active administrator session required.", None

    ok_name, clean_name = validate_name(full_name, "Admin full name")
    if not ok_name:
        return False, clean_name, None
    clean_username = (username or "").strip().lower()
    if len(clean_username) < 3 or len(clean_username) > 40:
        return False, "Admin username must be 3–40 characters.", None

    ok_ph, phone_10, _ = validate_indian_phone_with_country(phone)
    if not ok_ph:
        return False, phone_10, None
    ok_em, clean_email = validate_email(email)
    if not ok_em:
        return False, clean_email, None
    ok_pw, pw_msg = validate_password(password, confirm_password)
    if not ok_pw:
        return False, pw_msg, None

    dup = fetch_one(
        "SELECT admin_id FROM Admins WHERE username = ? OR mobile = ? OR LOWER(email) = LOWER(?)",
        (clean_username, phone_10, clean_email),
        db_path=db_path,
    )
    if dup is not None:
        return False, "An administrator account with this username, phone, or email already exists.", None

    pw_hash = hash_password(password)
    with transaction(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO Admins (full_name, username, mobile, email, password_hash, is_active)
            VALUES (?, ?, ?, ?, ?, 1)
            """,
            (clean_name, clean_username, phone_10, clean_email, pw_hash),
        )
        new_id = int(cur.lastrowid)

    log_activity(
        actor_id=int(actor_admin["admin_id"]) if authorized_by_admin else new_id,
        actor_role="admin",
        actor_name=actor_admin["full_name"] if authorized_by_admin else clean_name,
        activity_type="Admin Account Setup",
        description=f"Provisioned authorized administrator '{clean_username}'.",
        db_path=db_path,
    )
    created = fetch_one("SELECT * FROM Admins WHERE admin_id = ?", (new_id,), db_path=db_path)
    out = sanitize_user_for_display(created or {})
    out["role"] = "admin"
    return True, "Authorized administrator account created.", out


def request_admin_otp(
    phone: str,
    email: str,
    purpose: str = "login",
    channel_mode: str = "both",
    client_id: str = "local",
    now_epoch: Optional[int] = None,
    sms_transport: Optional[Callable[[str, str], None]] = None,
    email_transport: Optional[Callable[[str, str, str], None]] = None,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, int, dict[str, Any]]:
    """Generate a hashed 6-digit OTP challenge and send via SMS and/or Email gateways."""
    if purpose not in ("login", "password_reset"):
        return False, 400, {"message": "Invalid OTP purpose.", "missing_env_vars": []}
    if channel_mode not in ("both", "sms", "email"):
        return False, 400, {"message": "Invalid OTP channel mode.", "missing_env_vars": []}

    ok_ph, phone_10_or_err, phone_e164 = validate_indian_phone_with_country(phone)
    if not ok_ph:
        return False, 400, {"message": phone_10_or_err, "missing_env_vars": []}

    ok_em, clean_email_or_err = validate_email(email)
    if not ok_em:
        return False, 400, {"message": clean_email_or_err, "missing_env_vars": []}

    now_ep = int(now_epoch if now_epoch is not None else time.time())
    max_req = get_env_int("ADMIN_OTP_RATE_LIMIT_MAX", 5)
    win_sec = get_env_int("ADMIN_OTP_RATE_LIMIT_WINDOW_SECONDS", 900)
    ok_rate, wait_rate = _check_rate_limit(
        f"otp_req:{phone_10_or_err}:{clean_email_or_err}:{client_id}",
        max_req,
        win_sec,
        now_ep,
        record_attempt=True,
        db_path=db_path,
    )
    if not ok_rate:
        return False, 429, {
            "message": f"Too many OTP requests. Rate limit reached; retry in {wait_rate} seconds.",
            "retry_after_seconds": wait_rate,
            "missing_env_vars": [],
        }

    admin_row = _find_authorized_admin(phone_10_or_err, clean_email_or_err, db_path=db_path)
    if admin_row is None:
        return False, 401, {
            "message": "No active authorized administrator account matches both this +91 phone number and email ID.",
            "missing_env_vars": [],
        }

    # Check 30-second resend cooldown on the latest challenge
    latest = fetch_one(
        """
        SELECT challenge_id, resend_after_epoch, created_epoch
        FROM Admin_OTP_Challenges
        WHERE admin_id = ? AND purpose = ? AND status IN ('Active', 'Verified')
        ORDER BY challenge_id DESC LIMIT 1
        """,
        (admin_row["admin_id"], purpose),
        db_path=db_path,
    )
    if latest and now_ep < int(latest["resend_after_epoch"]):
        cooldown_left = int(latest["resend_after_epoch"]) - now_ep
        return False, 429, {
            "message": f"Please wait {cooldown_left}s before resending a new OTP.",
            "cooldown_remaining_seconds": cooldown_left,
            "missing_env_vars": [],
        }

    otp_code = generate_secure_otp()
    salt = secrets.token_hex(16)
    otp_digest = hash_otp(otp_code, salt)
    ttl_sec = get_env_int("ADMIN_OTP_TTL_SECONDS", 300)
    cooldown_sec = get_env_int("ADMIN_OTP_RESEND_COOLDOWN_SECONDS", 30)
    max_attempts = get_env_int("ADMIN_OTP_MAX_ATTEMPTS", 5)

    purpose_title = "Admin Login" if purpose == "login" else "Admin Password Reset"
    expiry_mins = max(1, ttl_sec // 60)

    sms_ok, sms_msg, sms_missing = (False, "Skipped (email-only channel)", [])
    email_ok, email_msg, email_missing = (False, "Skipped (sms-only channel)", [])

    if channel_mode in ("both", "sms"):
        sms_ok, sms_msg, sms_missing = send_sms_otp(
            phone_e164, otp_code, purpose=purpose_title, expiry_minutes=expiry_mins, transport=sms_transport
        )
    if channel_mode in ("both", "email"):
        email_ok, email_msg, email_missing = send_email_otp(
            clean_email_or_err, otp_code, purpose=purpose_title, expiry_minutes=expiry_mins, transport=email_transport
        )

    missing_vars = list(dict.fromkeys(sms_missing + email_missing))
    allow_single = get_env_bool("ADMIN_OTP_ALLOW_SINGLE_CHANNEL", False)

    if channel_mode == "sms":
        delivery_ok = sms_ok
    elif channel_mode == "email":
        delivery_ok = email_ok
    else:
        delivery_ok = (sms_ok and email_ok) or (allow_single and (sms_ok or email_ok))

    if not delivery_ok:
        return False, 503, {
            "message": f"Unable to deliver real OTP. {sms_msg} | {email_msg}".strip(),
            "sms_delivered": sms_ok,
            "sms_message": sms_msg,
            "email_delivered": email_ok,
            "email_message": email_msg,
            "missing_env_vars": missing_vars,
        }

    expires_ep = now_ep + ttl_sec
    resend_ep = now_ep + cooldown_sec
    sms_stat = "delivered" if sms_ok else ("skipped" if channel_mode == "email" else "failed")
    email_stat = "delivered" if email_ok else ("skipped" if channel_mode == "sms" else "failed")

    with transaction(db_path) as conn:
        # Invalidate any unconsumed older OTP challenges for this admin & purpose
        conn.execute(
            """
            UPDATE Admin_OTP_Challenges
            SET status = 'Superseded'
            WHERE admin_id = ? AND purpose = ? AND is_consumed = 0 AND status IN ('Active', 'Verified')
            """,
            (admin_row["admin_id"], purpose),
        )
        cur = conn.execute(
            """
            INSERT INTO Admin_OTP_Challenges (
                admin_id, purpose, phone_e164, email, otp_salt, otp_hash,
                sms_status, email_status, attempts, max_attempts, is_verified, is_consumed,
                status, created_epoch, resend_after_epoch, expires_epoch
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, 0, 0, 'Active', ?, ?, ?)
            """,
            (
                admin_row["admin_id"],
                purpose,
                phone_e164,
                clean_email_or_err,
                salt,
                otp_digest,
                sms_stat,
                email_stat,
                max_attempts,
                now_ep,
                resend_ep,
                expires_ep,
            ),
        )
        challenge_id = int(cur.lastrowid)

    log_activity(
        actor_id=admin_row["admin_id"],
        actor_role="admin",
        actor_name=admin_row["full_name"],
        activity_type="Admin OTP Requested",
        description=f"Issued hashed {purpose} OTP challenge #{challenge_id} (SMS: {sms_stat}, Email: {email_stat}).",
        db_path=db_path,
    )

    return True, 200, {
        "message": "6-digit OTP sent! Check your registered SMS & Email inbox.",
        "challenge_id": challenge_id,
        "phone_e164": phone_e164,
        "email": clean_email_or_err,
        "sms_delivered": sms_ok,
        "sms_message": sms_msg,
        "email_delivered": email_ok,
        "email_message": email_msg,
        "expires_epoch": expires_ep,
        "resend_after_epoch": resend_ep,
        "ttl_seconds": ttl_sec,
        "cooldown_seconds": cooldown_sec,
        "missing_env_vars": missing_vars,
    }


def verify_admin_otp(
    challenge_id: int,
    otp_code: str,
    purpose: str = "login",
    now_epoch: Optional[int] = None,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, int, dict[str, Any]]:
    """Verify entered 6-digit OTP against salted hash, enforcing 5-min expiry, attempt limit & single-use."""
    ok_fmt, clean_otp = validate_otp_code(otp_code)
    if not ok_fmt:
        return False, 400, {"message": clean_otp, "verified": False}

    ch = fetch_one(
        "SELECT * FROM Admin_OTP_Challenges WHERE challenge_id = ?",
        (int(challenge_id),),
        db_path=db_path,
    )
    if ch is None or ch["purpose"] != purpose:
        return False, 404, {"message": "OTP session not found. Please request a fresh OTP.", "verified": False}

    if ch["is_consumed"] or ch["status"] == "Consumed":
        return False, 400, {"message": "This OTP has already been used. Request a new OTP.", "verified": False}

    if ch["status"] == "Superseded":
        return False, 400, {"message": "A newer OTP was requested. Please use the latest OTP.", "verified": False}

    if ch["status"] == "Locked" or int(ch["attempts"]) >= int(ch["max_attempts"]):
        return False, 429, {
            "message": "Maximum incorrect OTP attempts reached. Please request a new OTP after cooldown.",
            "verified": False,
        }

    now_ep = int(now_epoch if now_epoch is not None else time.time())
    if now_ep > int(ch["expires_epoch"]) or ch["status"] == "Expired":
        with transaction(db_path) as conn:
            conn.execute(
                "UPDATE Admin_OTP_Challenges SET status = 'Expired' WHERE challenge_id = ?",
                (ch["challenge_id"],),
            )
        return False, 400, {"message": "OTP has expired (5-minute validity). Please click Resend OTP.", "verified": False}

    if ch["is_verified"] and ch["status"] == "Verified":
        return True, 200, {
            "message": "Phone and Email OTP already verified. Proceed to Login.",
            "verified": True,
            "challenge_id": ch["challenge_id"],
            "phone_verified": True,
            "email_verified": True,
            "expires_epoch": int(ch["expires_epoch"]),
        }

    if not verify_otp_hash(clean_otp, ch["otp_salt"], ch["otp_hash"]):
        new_attempts = int(ch["attempts"]) + 1
        max_att = int(ch["max_attempts"])
        new_status = "Locked" if new_attempts >= max_att else "Active"
        with transaction(db_path) as conn:
            conn.execute(
                "UPDATE Admin_OTP_Challenges SET attempts = ?, status = ? WHERE challenge_id = ?",
                (new_attempts, new_status, ch["challenge_id"]),
            )
        rem = max(0, max_att - new_attempts)
        if new_status == "Locked":
            return False, 429, {
                "message": "Invalid OTP. Too many failed attempts; this OTP is now locked. Request a new OTP.",
                "verified": False,
                "attempts_remaining": 0,
            }
        return False, 401, {
            "message": f"Invalid OTP. {rem} attempt(s) remaining.",
            "verified": False,
            "attempts_remaining": rem,
        }

    with transaction(db_path) as conn:
        conn.execute(
            """
            UPDATE Admin_OTP_Challenges
            SET is_verified = 1, status = 'Verified', verified_epoch = ?
            WHERE challenge_id = ?
            """,
            (now_ep, ch["challenge_id"]),
        )

    admin_row = fetch_one("SELECT full_name FROM Admins WHERE admin_id = ?", (ch["admin_id"],), db_path=db_path)
    log_activity(
        actor_id=ch["admin_id"],
        actor_role="admin",
        actor_name=(admin_row["full_name"] if admin_row else "Administrator"),
        activity_type="Admin OTP Verified",
        description=f"Verified {purpose} OTP challenge #{ch['challenge_id']} for phone & email.",
        db_path=db_path,
    )

    return True, 200, {
        "message": "Phone (+91) and Email OTP verified successfully.",
        "verified": True,
        "challenge_id": ch["challenge_id"],
        "phone_verified": True,
        "email_verified": True,
        "expires_epoch": int(ch["expires_epoch"]),
    }


def authenticate_admin_with_otp(
    phone: str,
    email: str,
    password: str,
    challenge_id: int,
    client_id: str = "local",
    now_epoch: Optional[int] = None,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, int, dict[str, Any]]:
    """Authenticate Admin with Phone + Email + Password + Verified Single-Use OTP and issue HS256 JWT."""
    ok_ph, phone_10, phone_e164 = validate_indian_phone_with_country(phone)
    if not ok_ph:
        return False, 400, {"message": phone_10}

    ok_em, clean_email = validate_email(email)
    if not ok_em:
        return False, 400, {"message": clean_email}

    if not password:
        return False, 400, {"message": "Administrator password is required."}

    now_ep = int(now_epoch if now_epoch is not None else time.time())
    ok_rate, wait_rate = _check_rate_limit(
        f"login_fail:{phone_10}:{client_id}",
        max_requests=5,
        window_seconds=900,
        now_ep=now_ep,
        record_attempt=False,
        db_path=db_path,
    )
    if not ok_rate:
        return False, 429, {"message": f"Too many failed login attempts. Try again in {wait_rate} seconds."}

    admin_row = _find_authorized_admin(phone_10, clean_email, db_path=db_path)
    if admin_row is None or not verify_password(password, admin_row["password_hash"]):
        _check_rate_limit(
            f"login_fail:{phone_10}:{client_id}",
            max_requests=5,
            window_seconds=900,
            now_ep=now_ep,
            record_attempt=True,
            db_path=db_path,
        )
        return False, 401, {"message": "Invalid phone number, email ID, or password."}

    if not challenge_id:
        return False, 400, {"message": "Please complete OTP verification before logging in."}

    ch = fetch_one(
        "SELECT * FROM Admin_OTP_Challenges WHERE challenge_id = ?",
        (int(challenge_id),),
        db_path=db_path,
    )
    if ch is None or int(ch["admin_id"]) != int(admin_row["admin_id"]) or ch["purpose"] != "login":
        return False, 401, {"message": "OTP session does not match this administrator account."}

    if ch["is_consumed"] or ch["status"] == "Consumed":
        return False, 401, {"message": "This OTP has already been used. Please request a fresh OTP."}

    if now_ep > int(ch["expires_epoch"]) or ch["status"] == "Expired":
        with transaction(db_path) as conn:
            conn.execute("UPDATE Admin_OTP_Challenges SET status = 'Expired' WHERE challenge_id = ?", (ch["challenge_id"],))
        return False, 401, {"message": "Verified OTP expired (5-minute limit). Please request a fresh OTP."}

    if not ch["is_verified"] or ch["status"] != "Verified":
        return False, 401, {"message": "Please verify your 6-digit OTP first using the Verify OTP button."}

    jwt_ttl = get_env_int("ADMIN_JWT_TTL_SECONDS", 7200)
    jti = secrets.token_hex(16)
    jwt_exp = now_ep + jwt_ttl

    with transaction(db_path) as conn:
        # Consume OTP strictly once (guard against race conditions via WHERE is_consumed = 0)
        cur = conn.execute(
            """
            UPDATE Admin_OTP_Challenges
            SET is_consumed = 1, status = 'Consumed'
            WHERE challenge_id = ? AND is_consumed = 0 AND is_verified = 1
            """,
            (ch["challenge_id"],),
        )
        if cur.rowcount != 1:
            return False, 401, {"message": "OTP already consumed. Request a new OTP."}

        conn.execute(
            "UPDATE Admins SET last_login_at = datetime('now', 'localtime') WHERE admin_id = ?",
            (admin_row["admin_id"],),
        )
        conn.execute(
            """
            INSERT INTO Admin_Sessions (jti, admin_id, expires_epoch, is_revoked)
            VALUES (?, ?, ?, 0)
            """,
            (jti, admin_row["admin_id"], jwt_exp),
        )

    token = create_admin_jwt(admin_row, jti=jti, expires_epoch=jwt_exp, issued_epoch=now_ep)
    sanitized = sanitize_user_for_display(admin_row)
    sanitized["admin_role"] = admin_row.get("role", "admin")
    sanitized["role"] = "admin"
    sanitized["user_id"] = admin_row["admin_id"]

    log_activity(
        actor_id=admin_row["admin_id"],
        actor_role="admin",
        actor_name=admin_row["full_name"],
        activity_type="Login Activity",
        description=f"Administrator signed in via +91 phone ({phone_e164[-4:]}), email, password & OTP.",
        db_path=db_path,
    )
    return True, 200, {
        "message": "Administrator login successful.",
        "token": token,
        "token_type": "Bearer",
        "expires_epoch": jwt_exp,
        "admin": sanitized,
    }


def reset_admin_password_with_otp(
    phone: str,
    email: str,
    challenge_id: int,
    new_password: str,
    confirm_password: str,
    otp_code: Optional[str] = None,
    now_epoch: Optional[int] = None,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, int, dict[str, Any]]:
    """Verify password-reset OTP challenge, update Admin password hash, consume OTP & revoke active sessions."""
    ok_ph, phone_10, _ = validate_indian_phone_with_country(phone)
    if not ok_ph:
        return False, 400, {"message": phone_10}

    ok_em, clean_email = validate_email(email)
    if not ok_em:
        return False, 400, {"message": clean_email}

    ok_pw, pw_msg = validate_admin_password(new_password, confirm_password)
    if not ok_pw:
        return False, 400, {"message": pw_msg}

    admin_row = _find_authorized_admin(phone_10, clean_email, db_path=db_path)
    if admin_row is None:
        return False, 404, {"message": "Active authorized administrator account not found."}

    now_ep = int(now_epoch if now_epoch is not None else time.time())
    if otp_code:
        ok_v, code_v, payload_v = verify_admin_otp(
            challenge_id=challenge_id,
            otp_code=otp_code,
            purpose="password_reset",
            now_epoch=now_ep,
            db_path=db_path,
        )
        if not ok_v:
            return False, code_v, payload_v

    ch = fetch_one("SELECT * FROM Admin_OTP_Challenges WHERE challenge_id = ?", (int(challenge_id),), db_path=db_path)
    if (
        ch is None
        or int(ch["admin_id"]) != int(admin_row["admin_id"])
        or ch["purpose"] != "password_reset"
        or ch["is_consumed"]
        or not ch["is_verified"]
        or now_ep > int(ch["expires_epoch"])
    ):
        return False, 401, {"message": "Verified and unexpired password-reset OTP is required."}

    new_hash = hash_password_bcrypt(new_password)
    with transaction(db_path) as conn:
        cur = conn.execute(
            """
            UPDATE Admin_OTP_Challenges
            SET is_consumed = 1, status = 'Consumed'
            WHERE challenge_id = ? AND is_consumed = 0 AND is_verified = 1
            """,
            (ch["challenge_id"],),
        )
        if cur.rowcount != 1:
            return False, 401, {"message": "Reset OTP already consumed."}

        conn.execute(
            "UPDATE Admins SET password_hash = ? WHERE admin_id = ?",
            (new_hash, admin_row["admin_id"]),
        )
        conn.execute(
            "UPDATE Admin_Sessions SET is_revoked = 1, revoked_at = datetime('now', 'localtime') WHERE admin_id = ? AND is_revoked = 0",
            (admin_row["admin_id"],),
        )

    log_activity(
        actor_id=admin_row["admin_id"],
        actor_role="admin",
        actor_name=admin_row["full_name"],
        activity_type="Admin Password Reset",
        description="Administrator password reset after dual-channel OTP verification.",
        db_path=db_path,
    )
    return True, 200, {"message": "Administrator password updated successfully. You can now sign in with your new password."}


def request_admin_login_otp_by_email(
    email: str,
    password: str,
    client_id: str = "local",
    now_epoch: Optional[int] = None,
    sms_transport: Optional[Callable[[str, str], None]] = None,
    email_transport: Optional[Callable[[str, str, str], None]] = None,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, int, dict[str, Any]]:
    """Verify Registered Email + Password + Approval Status, then dispatch real 6-digit OTP to Email & +91 SMS."""
    ok_em, clean_email = validate_email(email)
    if not ok_em:
        return False, 400, {"message": clean_email, "missing_env_vars": []}
    if not password:
        return False, 400, {"message": "Password is required before requesting login OTP.", "missing_env_vars": []}

    now_ep = int(now_epoch if now_epoch is not None else time.time())
    ok_rate, wait_rate = _check_rate_limit(
        f"login_fail_email:{clean_email}:{client_id}",
        max_requests=5,
        window_seconds=900,
        now_ep=now_ep,
        record_attempt=False,
        db_path=db_path,
    )
    if not ok_rate:
        return False, 429, {"message": f"Too many failed login attempts. Retry in {wait_rate}s.", "missing_env_vars": []}

    admin_row = fetch_one("SELECT * FROM Admins WHERE LOWER(email) = LOWER(?) LIMIT 1", (clean_email,), db_path=db_path)
    if admin_row is None or not verify_password(password, admin_row["password_hash"]):
        _check_rate_limit(
            f"login_fail_email:{clean_email}:{client_id}",
            max_requests=5,
            window_seconds=900,
            now_ep=now_ep,
            record_attempt=True,
            db_path=db_path,
        )
        return False, 401, {"message": "Invalid email ID or password.", "missing_env_vars": []}

    approval = admin_row.get("approval_status", "Approved")
    if approval == "Pending Approval":
        return False, 403, {
            "message": "Your Admin registration is pending Super-Admin approval. Ask an authorized Super-Admin to approve your account.",
            "missing_env_vars": [],
        }
    if approval != "Approved" or not admin_row["is_active"]:
        return False, 403, {"message": "Administrator account is inactive or rejected.", "missing_env_vars": []}

    return request_admin_otp(
        phone=f"+91{admin_row['mobile']}",
        email=admin_row["email"],
        purpose="login",
        channel_mode="both",
        client_id=client_id,
        now_epoch=now_ep,
        sms_transport=sms_transport,
        email_transport=email_transport,
        db_path=db_path,
    )


def authenticate_admin_by_email_with_otp(
    email: str,
    password: str,
    challenge_id: int,
    client_id: str = "local",
    now_epoch: Optional[int] = None,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, int, dict[str, Any]]:
    """Verify Registered Email ID + Password + Verified Single-Use OTP and issue HS256 JWT."""
    ok_em, clean_email = validate_email(email)
    if not ok_em:
        return False, 400, {"message": clean_email}
    admin_row = fetch_one("SELECT mobile, email, approval_status, is_active FROM Admins WHERE LOWER(email) = LOWER(?) LIMIT 1", (clean_email,), db_path=db_path)
    if admin_row is None:
        return False, 401, {"message": "Invalid email ID or password."}
    if admin_row.get("approval_status", "Approved") != "Approved":
        return False, 403, {"message": "Your Admin account is awaiting Super-Admin approval."}
    return authenticate_admin_with_otp(
        phone=admin_row["mobile"],
        email=admin_row["email"],
        password=password,
        challenge_id=challenge_id,
        client_id=client_id,
        now_epoch=now_epoch,
        db_path=db_path,
    )


def request_forgot_password_otp_by_email(
    email: str,
    client_id: str = "local",
    now_epoch: Optional[int] = None,
    sms_transport: Optional[Callable[[str, str], None]] = None,
    email_transport: Optional[Callable[[str, str, str], None]] = None,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, int, dict[str, Any]]:
    """Look up active approved Admin by registered Email ID and dispatch Forgot-Password OTP."""
    ok_em, clean_email = validate_email(email)
    if not ok_em:
        return False, 400, {"message": clean_email, "missing_env_vars": []}
    admin_row = fetch_one(
        "SELECT mobile, email, is_active, approval_status FROM Admins WHERE LOWER(email) = LOWER(?) LIMIT 1",
        (clean_email,),
        db_path=db_path,
    )
    if admin_row is None or not admin_row["is_active"] or admin_row.get("approval_status", "Approved") != "Approved":
        return False, 404, {"message": "No active approved administrator account found for this email ID.", "missing_env_vars": []}
    return request_admin_otp(
        phone=f"+91{admin_row['mobile']}",
        email=admin_row["email"],
        purpose="password_reset",
        channel_mode="both",
        client_id=client_id,
        now_epoch=now_epoch,
        sms_transport=sms_transport,
        email_transport=email_transport,
        db_path=db_path,
    )


def reset_admin_password_by_email_with_otp(
    email: str,
    challenge_id: int,
    new_password: str,
    confirm_password: str,
    otp_code: Optional[str] = None,
    now_epoch: Optional[int] = None,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, int, dict[str, Any]]:
    """Reset Admin password using registered Email ID + verified OTP + strong password rules."""
    ok_em, clean_email = validate_email(email)
    if not ok_em:
        return False, 400, {"message": clean_email}
    admin_row = fetch_one(
        "SELECT mobile, email, is_active FROM Admins WHERE LOWER(email) = LOWER(?) LIMIT 1",
        (clean_email,),
        db_path=db_path,
    )
    if admin_row is None or not admin_row["is_active"]:
        return False, 404, {"message": "Active authorized administrator account not found."}
    return reset_admin_password_with_otp(
        phone=admin_row["mobile"],
        email=admin_row["email"],
        challenge_id=challenge_id,
        new_password=new_password,
        confirm_password=confirm_password,
        otp_code=otp_code,
        now_epoch=now_epoch,
        db_path=db_path,
    )


def request_registration_otp(
    channel: str,
    target_value: str,
    client_id: str = "local",
    now_epoch: Optional[int] = None,
    sms_transport: Optional[Callable[[str, str], None]] = None,
    email_transport: Optional[Callable[[str, str, str], None]] = None,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, int, dict[str, Any]]:
    """Generate and deliver a 6-digit registration OTP to either Email ID or +91 Phone Number."""
    if channel not in ("email", "phone"):
        return False, 400, {"message": "Invalid verification channel.", "missing_env_vars": []}

    if channel == "email":
        ok_t, clean_target = validate_email(target_value)
        if not ok_t:
            return False, 400, {"message": clean_target, "missing_env_vars": []}
        dup = fetch_one("SELECT admin_id FROM Admins WHERE LOWER(email) = LOWER(?)", (clean_target,), db_path=db_path)
        if dup is not None:
            return False, 409, {"message": "An administrator account is already registered with this Email ID.", "missing_env_vars": []}
    else:
        ok_p, digits_10, phone_e164 = validate_indian_phone_with_country(target_value)
        if not ok_p:
            return False, 400, {"message": digits_10, "missing_env_vars": []}
        clean_target = phone_e164
        dup = fetch_one("SELECT admin_id FROM Admins WHERE mobile = ?", (digits_10,), db_path=db_path)
        if dup is not None:
            return False, 409, {"message": "An administrator account is already registered with this +91 phone number.", "missing_env_vars": []}

    now_ep = int(now_epoch if now_epoch is not None else time.time())
    max_req = get_env_int("ADMIN_OTP_RATE_LIMIT_MAX", 5)
    win_sec = get_env_int("ADMIN_OTP_RATE_LIMIT_WINDOW_SECONDS", 900)
    ok_rate, wait_rate = _check_rate_limit(
        f"reg_otp:{channel}:{clean_target}:{client_id}",
        max_req,
        win_sec,
        now_ep,
        record_attempt=True,
        db_path=db_path,
    )
    if not ok_rate:
        return False, 429, {"message": f"Too many OTP requests. Retry in {wait_rate}s.", "missing_env_vars": []}

    latest = fetch_one(
        """
        SELECT reg_otp_id, resend_after_epoch
        FROM Admin_Registration_OTPs
        WHERE channel = ? AND target_value = ? AND status IN ('Active', 'Verified')
        ORDER BY reg_otp_id DESC LIMIT 1
        """,
        (channel, clean_target),
        db_path=db_path,
    )
    if latest and now_ep < int(latest["resend_after_epoch"]):
        wait_cd = int(latest["resend_after_epoch"]) - now_ep
        return False, 429, {
            "message": f"Please wait {wait_cd}s before resending the {channel} OTP.",
            "cooldown_remaining_seconds": wait_cd,
            "missing_env_vars": [],
        }

    otp_code = generate_secure_otp()
    salt = secrets.token_hex(16)
    otp_digest = hash_otp(otp_code, salt)
    ttl_sec = get_env_int("ADMIN_OTP_TTL_SECONDS", 300)
    cooldown_sec = get_env_int("ADMIN_OTP_RESEND_COOLDOWN_SECONDS", 30)
    max_att = get_env_int("ADMIN_OTP_MAX_ATTEMPTS", 5)
    expiry_mins = max(1, ttl_sec // 60)

    if channel == "email":
        ok_send, msg_send, missing_vars = send_email_otp(
            clean_target, otp_code, purpose="Admin Registration Email Verification", expiry_minutes=expiry_mins, transport=email_transport
        )
    else:
        ok_send, msg_send, missing_vars = send_sms_otp(
            clean_target, otp_code, purpose="Admin Registration Phone Verification", expiry_minutes=expiry_mins, transport=sms_transport
        )

    if not ok_send:
        return False, 503, {"message": msg_send, "missing_env_vars": missing_vars}

    expires_ep = now_ep + ttl_sec
    resend_ep = now_ep + cooldown_sec
    with transaction(db_path) as conn:
        conn.execute(
            """
            UPDATE Admin_Registration_OTPs
            SET status = 'Superseded'
            WHERE channel = ? AND target_value = ? AND is_consumed = 0 AND status IN ('Active', 'Verified')
            """,
            (channel, clean_target),
        )
        cur = conn.execute(
            """
            INSERT INTO Admin_Registration_OTPs (
                channel, target_value, otp_salt, otp_hash, attempts, max_attempts,
                is_verified, is_consumed, status, created_epoch, resend_after_epoch, expires_epoch
            )
            VALUES (?, ?, ?, ?, 0, ?, 0, 0, 'Active', ?, ?, ?)
            """,
            (channel, clean_target, salt, otp_digest, max_att, now_ep, resend_ep, expires_ep),
        )
        reg_otp_id = int(cur.lastrowid)

    return True, 200, {
        "message": msg_send,
        "reg_otp_id": reg_otp_id,
        "channel": channel,
        "target_value": clean_target,
        "expires_epoch": expires_ep,
        "resend_after_epoch": resend_ep,
        "missing_env_vars": [],
    }


def verify_registration_otp(
    channel: str,
    reg_otp_id: int,
    target_value: str,
    otp_code: str,
    now_epoch: Optional[int] = None,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, int, dict[str, Any]]:
    """Verify a 6-digit registration OTP against its salted HMAC hash."""
    if channel == "email":
        ok_t, clean_target = validate_email(target_value)
        if not ok_t:
            return False, 400, {"message": clean_target, "verified": False}
    elif channel == "phone":
        ok_p, digits_or_err, phone_e164 = validate_indian_phone_with_country(target_value)
        if not ok_p:
            return False, 400, {"message": digits_or_err, "verified": False}
        clean_target = phone_e164
    else:
        return False, 400, {"message": "Invalid channel.", "verified": False}

    ok_fmt, clean_otp = validate_otp_code(otp_code)
    if not ok_fmt:
        return False, 400, {"message": clean_otp, "verified": False}

    row = fetch_one(
        "SELECT * FROM Admin_Registration_OTPs WHERE reg_otp_id = ? AND channel = ? AND target_value = ?",
        (int(reg_otp_id), channel, clean_target),
        db_path=db_path,
    )
    if row is None:
        return False, 404, {"message": f"No active {channel} OTP found for {clean_target}.", "verified": False}

    if row["is_consumed"] or row["status"] == "Consumed":
        return False, 400, {"message": "This OTP has already been used.", "verified": False}
    if row["status"] == "Superseded":
        return False, 400, {"message": "A newer OTP was requested. Use the latest OTP.", "verified": False}
    if row["status"] == "Locked" or int(row["attempts"]) >= int(row["max_attempts"]):
        return False, 429, {"message": "Maximum wrong attempts reached. Request a new OTP.", "verified": False}

    now_ep = int(now_epoch if now_epoch is not None else time.time())
    if now_ep > int(row["expires_epoch"]) or row["status"] == "Expired":
        with transaction(db_path) as conn:
            conn.execute("UPDATE Admin_Registration_OTPs SET status = 'Expired' WHERE reg_otp_id = ?", (row["reg_otp_id"],))
        return False, 400, {"message": "OTP expired after 5 minutes. Please resend OTP.", "verified": False}

    if not verify_otp_hash(clean_otp, row["otp_salt"], row["otp_hash"]):
        new_att = int(row["attempts"]) + 1
        max_att = int(row["max_attempts"])
        new_status = "Locked" if new_att >= max_att else "Active"
        with transaction(db_path) as conn:
            conn.execute(
                "UPDATE Admin_Registration_OTPs SET attempts = ?, status = ? WHERE reg_otp_id = ?",
                (new_att, new_status, row["reg_otp_id"]),
            )
        rem = max(0, max_att - new_att)
        code = 429 if new_status == "Locked" else 401
        msg = "Invalid OTP. Too many failed attempts; OTP locked." if new_status == "Locked" else f"Invalid {channel} OTP. {rem} attempt(s) left."
        return False, code, {"message": msg, "verified": False, "attempts_remaining": rem}

    with transaction(db_path) as conn:
        conn.execute(
            """
            UPDATE Admin_Registration_OTPs
            SET is_verified = 1, status = 'Verified', verified_epoch = ?
            WHERE reg_otp_id = ?
            """,
            (now_ep, row["reg_otp_id"]),
        )

    return True, 200, {
        "message": f"{channel.title()} OTP verified successfully!",
        "verified": True,
        "reg_otp_id": row["reg_otp_id"],
        "channel": channel,
        "target_value": clean_target,
    }


def _hash_invitation_code(code: str) -> str:
    return hmac.new(get_jwt_secret().encode("utf-8"), code.strip().encode("utf-8"), hashlib.sha256).hexdigest()


def create_super_admin_invitation(
    actor_admin: dict[str, Any],
    invited_email: str,
    target_role: str = "admin",
    ttl_hours: int = 24,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, int, dict[str, Any]]:
    """Allow an authorized Super-Admin to generate a one-time invitation code for an Admin candidate."""
    if not actor_admin or actor_admin.get("role") != "admin" or actor_admin.get("admin_role") != "super_admin":
        return False, 403, {"message": "Only a Super-Admin can issue Admin invitations."}
    if target_role not in ("admin", "super_admin"):
        return False, 400, {"message": "Invalid target admin role."}
    ok_em, clean_email = validate_email(invited_email)
    if not ok_em:
        return False, 400, {"message": clean_email}

    plain_code = f"INV-{secrets.token_hex(4).upper()}-{secrets.token_hex(4).upper()}"
    code_hash = _hash_invitation_code(plain_code)
    expires_ep = int(time.time()) + max(1, ttl_hours) * 3600

    with transaction(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO Admin_Invitations (code_hash, invited_email, target_role, created_by_admin_id, is_used, expires_epoch)
            VALUES (?, ?, ?, ?, 0, ?)
            """,
            (code_hash, clean_email, target_role, int(actor_admin["admin_id"]), expires_ep),
        )
        inv_id = int(cur.lastrowid)

    log_activity(
        actor_id=int(actor_admin["admin_id"]),
        actor_role="admin",
        actor_name=actor_admin["full_name"],
        activity_type="Admin Invitation Issued",
        description=f"Issued invitation #{inv_id} for {clean_email} ({target_role}).",
        db_path=db_path,
    )
    return True, 201, {
        "message": f"One-time invitation code created for {clean_email}. Share it securely with the invitee.",
        "invitation_id": inv_id,
        "invitation_code": plain_code,
        "invited_email": clean_email,
        "target_role": target_role,
        "expires_epoch": expires_ep,
    }


def register_admin_account(
    full_name: str,
    admin_code: str,
    phone: str,
    email: str,
    password: str,
    confirm_password: str,
    email_reg_otp_id: int,
    phone_reg_otp_id: int,
    invitation_code: str = "",
    now_epoch: Optional[int] = None,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, int, dict[str, Any]]:
    """Register a new Admin after verifying strong bcrypt password, Email OTP, Phone OTP & Invitation/Super-Admin approval."""
    ok_name, clean_name = validate_name(full_name, "Full Name")
    if not ok_name:
        return False, 400, {"message": clean_name}

    ok_code, clean_code = validate_admin_code(admin_code)
    if not ok_code:
        return False, 400, {"message": clean_code}

    ok_ph, digits_10, phone_e164 = validate_indian_phone_with_country(phone)
    if not ok_ph:
        return False, 400, {"message": digits_10}

    ok_em, clean_email = validate_email(email)
    if not ok_em:
        return False, 400, {"message": clean_email}

    ok_pw, pw_msg = validate_admin_password(password, confirm_password)
    if not ok_pw:
        return False, 400, {"message": pw_msg}

    dup = fetch_one(
        "SELECT admin_id FROM Admins WHERE admin_code = ? OR username = ? OR mobile = ? OR LOWER(email) = LOWER(?)",
        (clean_code, clean_code.lower(), digits_10, clean_email),
        db_path=db_path,
    )
    if dup is not None:
        return False, 409, {"message": "An administrator with this Admin ID, Phone, or Email ID already exists."}

    now_ep = int(now_epoch if now_epoch is not None else time.time())
    em_otp = fetch_one(
        "SELECT * FROM Admin_Registration_OTPs WHERE reg_otp_id = ? AND channel = 'email' AND target_value = ?",
        (int(email_reg_otp_id or 0), clean_email),
        db_path=db_path,
    )
    ph_otp = fetch_one(
        "SELECT * FROM Admin_Registration_OTPs WHERE reg_otp_id = ? AND channel = 'phone' AND target_value = ?",
        (int(phone_reg_otp_id or 0), phone_e164),
        db_path=db_path,
    )
    if not em_otp or not em_otp["is_verified"] or em_otp["is_consumed"] or now_ep > int(em_otp["expires_epoch"]):
        return False, 401, {"message": "Please complete valid Email OTP verification before registering."}
    if not ph_otp or not ph_otp["is_verified"] or ph_otp["is_consumed"] or now_ep > int(ph_otp["expires_epoch"]):
        return False, 401, {"message": "Please complete valid Phone (+91) OTP verification before registering."}

    # Check authorization: valid Super-Admin Invitation Code / ADMIN_SETUP_KEY -> immediate Approved; otherwise Pending Approval
    clean_invite = (invitation_code or "").strip()
    approval_status = "Pending Approval"
    assigned_role = "admin"
    invited_by_id: Optional[int] = None
    inv_row_to_consume: Optional[int] = None

    setup_key = get_env("ADMIN_SETUP_KEY")
    if clean_invite:
        inv_hash = _hash_invitation_code(clean_invite)
        inv = fetch_one(
            """
            SELECT * FROM Admin_Invitations
            WHERE code_hash = ? AND LOWER(invited_email) = LOWER(?) AND is_used = 0 AND expires_epoch >= ?
            """,
            (inv_hash, clean_email, now_ep),
            db_path=db_path,
        )
        if inv is not None:
            approval_status = "Approved"
            assigned_role = inv["target_role"]
            invited_by_id = inv["created_by_admin_id"]
            inv_row_to_consume = int(inv["invitation_id"])
        elif setup_key and hmac.compare_digest(clean_invite, setup_key):
            approval_status = "Approved"
        else:
            return False, 403, {"message": "Invalid, expired, or email-mismatched Super-Admin Invitation Code."}

    pw_hash = hash_password_bcrypt(password)
    with transaction(db_path) as conn:
        c1 = conn.execute(
            "UPDATE Admin_Registration_OTPs SET is_consumed = 1, status = 'Consumed' WHERE reg_otp_id = ? AND is_consumed = 0",
            (em_otp["reg_otp_id"],),
        )
        c2 = conn.execute(
            "UPDATE Admin_Registration_OTPs SET is_consumed = 1, status = 'Consumed' WHERE reg_otp_id = ? AND is_consumed = 0",
            (ph_otp["reg_otp_id"],),
        )
        if c1.rowcount != 1 or c2.rowcount != 1:
            return False, 409, {"message": "Registration OTP already consumed."}

        cur = conn.execute(
            """
            INSERT INTO Admins (
                admin_code, full_name, username, mobile, email, password_hash,
                role, email_verified, phone_verified, approval_status, invited_by_admin_id, is_active
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, 1, ?, ?, 1)
            """,
            (
                clean_code,
                clean_name,
                clean_code.lower(),
                digits_10,
                clean_email,
                pw_hash,
                assigned_role,
                approval_status,
                invited_by_id,
            ),
        )
        new_admin_id = int(cur.lastrowid)

        if inv_row_to_consume is not None:
            conn.execute(
                "UPDATE Admin_Invitations SET is_used = 1, used_by_admin_id = ? WHERE invitation_id = ?",
                (new_admin_id, inv_row_to_consume),
            )

    log_activity(
        actor_id=new_admin_id,
        actor_role="admin",
        actor_name=clean_name,
        activity_type="Admin Registration",
        description=f"Registered Admin '{clean_code}' ({clean_email}) with status '{approval_status}'.",
        db_path=db_path,
    )
    created = fetch_one("SELECT * FROM Admins WHERE admin_id = ?", (new_admin_id,), db_path=db_path)
    out = sanitize_user_for_display(created or {})
    out["admin_role"] = assigned_role
    out["role"] = "admin"

    msg = (
        f"Admin '{clean_code}' registered and approved via invitation! You can now Sign In."
        if approval_status == "Approved"
        else f"Admin '{clean_code}' registered! Status is Pending Approval — an authorized Super-Admin must approve your account before Sign In."
    )
    return True, 201, {"message": msg, "approval_status": approval_status, "admin": out}


def get_pending_admin_registrations(db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    """List Admin accounts awaiting Super-Admin approval (sanitized, never exposes password hashes)."""
    rows = fetch_all(
        """
        SELECT admin_id, admin_code, full_name, mobile, email, role, email_verified, phone_verified, approval_status, is_active, created_at
        FROM Admins
        ORDER BY CASE approval_status WHEN 'Pending Approval' THEN 0 ELSE 1 END, admin_id DESC
        """,
        db_path=db_path,
    )
    return rows


def update_admin_approval_status(
    super_admin: dict[str, Any],
    target_admin_id: int,
    new_status: str,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, int, dict[str, Any]]:
    """Approve or reject a pending Admin registration (Super-Admin only)."""
    if not super_admin or super_admin.get("role") != "admin" or super_admin.get("admin_role") != "super_admin":
        return False, 403, {"message": "Only a Super-Admin can approve or reject Admin accounts."}
    if new_status not in ("Approved", "Rejected"):
        return False, 400, {"message": "Invalid approval decision."}

    target = fetch_one("SELECT * FROM Admins WHERE admin_id = ?", (int(target_admin_id),), db_path=db_path)
    if target is None:
        return False, 404, {"message": "Target administrator record not found."}
    if target["admin_id"] == super_admin.get("admin_id") and new_status == "Rejected":
        return False, 400, {"message": "You cannot reject your own active Super-Admin account."}

    with transaction(db_path) as conn:
        conn.execute(
            "UPDATE Admins SET approval_status = ?, invited_by_admin_id = COALESCE(invited_by_admin_id, ?) WHERE admin_id = ?",
            (new_status, int(super_admin["admin_id"]), int(target_admin_id)),
        )

    log_activity(
        actor_id=int(super_admin["admin_id"]),
        actor_role="admin",
        actor_name=super_admin["full_name"],
        activity_type="Admin Approval Updated",
        description=f"Super-Admin set Admin '{target.get('admin_code') or target['username']}' status to '{new_status}'.",
        db_path=db_path,
    )
    return True, 200, {"message": f"Admin account '{target.get('admin_code') or target['username']}' marked as {new_status}."}


def _find_admin_by_identity(
    full_name: str,
    phone_10: str,
    email: str,
    db_path: Optional[str | Path] = None,
) -> Optional[dict[str, Any]]:
    """Lookup Admin account matching Full Name, 10-digit Indian phone, and Email ID."""
    return fetch_one(
        """
        SELECT * FROM Admins
        WHERE LOWER(TRIM(full_name)) = LOWER(?)
          AND mobile = ?
          AND LOWER(TRIM(email)) = LOWER(?)
        LIMIT 1
        """,
        (full_name.strip(), phone_10, email.strip()),
        db_path=db_path,
    )


def authenticate_admin_direct(
    full_name: str,
    phone: str,
    email: str,
    password: str,
    client_id: str = "local",
    now_epoch: Optional[int] = None,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, int, dict[str, Any]]:
    """Authenticate Admin directly via Name, Email ID, +91 Phone Number, and Password (without OTP) and issue HS256 JWT."""
    ok_name, clean_name = validate_name(full_name, "Full Name")
    if not ok_name:
        return False, 400, {"message": clean_name}

    ok_em, clean_email = validate_email(email)
    if not ok_em:
        return False, 400, {"message": clean_email}

    ok_ph, phone_10, phone_e164 = validate_indian_phone_with_country(phone)
    if not ok_ph:
        return False, 400, {"message": phone_10}

    if not password:
        return False, 400, {"message": "Administrator password is required."}

    now_ep = int(now_epoch if now_epoch is not None else time.time())
    ok_rate, wait_rate = _check_rate_limit(
        f"login_fail_direct:{phone_10}:{clean_email}:{client_id}",
        max_requests=5,
        window_seconds=900,
        now_ep=now_ep,
        record_attempt=False,
        db_path=db_path,
    )
    if not ok_rate:
        return False, 429, {"message": f"Too many failed login attempts. Try again in {wait_rate} seconds."}

    admin_row = _find_admin_by_identity(clean_name, phone_10, clean_email, db_path=db_path)
    if admin_row is None or not verify_password(password, admin_row["password_hash"]):
        _check_rate_limit(
            f"login_fail_direct:{phone_10}:{clean_email}:{client_id}",
            max_requests=5,
            window_seconds=900,
            now_ep=now_ep,
            record_attempt=True,
            db_path=db_path,
        )
        return False, 401, {"message": "Invalid Name, Email ID, Phone Number, or Password."}

    approval = admin_row.get("approval_status", "Approved")
    if approval == "Pending Approval":
        return False, 403, {
            "message": "Your Admin registration is pending Super-Admin approval. Ask an authorized Super-Admin to approve your account."
        }
    if approval != "Approved" or not admin_row["is_active"]:
        return False, 403, {"message": "Administrator account is inactive or rejected."}

    jwt_ttl = get_env_int("ADMIN_JWT_TTL_SECONDS", 7200)
    jti = secrets.token_hex(16)
    jwt_exp = now_ep + jwt_ttl

    with transaction(db_path) as conn:
        conn.execute(
            "UPDATE Admins SET last_login_at = datetime('now', 'localtime') WHERE admin_id = ?",
            (admin_row["admin_id"],),
        )
        conn.execute(
            """
            INSERT INTO Admin_Sessions (jti, admin_id, expires_epoch, is_revoked)
            VALUES (?, ?, ?, 0)
            """,
            (jti, admin_row["admin_id"], jwt_exp),
        )

    token = create_admin_jwt(admin_row, jti=jti, expires_epoch=jwt_exp, issued_epoch=now_ep)
    sanitized = sanitize_user_for_display(admin_row)
    sanitized["admin_role"] = admin_row.get("role", "admin")
    sanitized["role"] = "admin"
    sanitized["user_id"] = admin_row["admin_id"]

    log_activity(
        actor_id=admin_row["admin_id"],
        actor_role="admin",
        actor_name=admin_row["full_name"],
        activity_type="Login Activity",
        description=f"Administrator signed in via Name, Email ID, +91 Phone ({phone_e164[-4:]}) & Password.",
        db_path=db_path,
    )
    return True, 200, {
        "message": "Administrator login successful.",
        "token": token,
        "token_type": "Bearer",
        "expires_epoch": jwt_exp,
        "admin": sanitized,
    }


def register_admin_direct(
    full_name: str,
    email: str,
    phone: str,
    password: str,
    confirm_password: str,
    admin_code: str = "",
    invitation_code: str = "",
    now_epoch: Optional[int] = None,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, int, dict[str, Any]]:
    """Register a new Admin with Name, Email, +91 Phone, strong bcrypt Password & Invitation/Super-Admin approval (no OTP)."""
    ok_name, clean_name = validate_name(full_name, "Full Name")
    if not ok_name:
        return False, 400, {"message": clean_name}

    ok_em, clean_email = validate_email(email)
    if not ok_em:
        return False, 400, {"message": clean_email}

    ok_ph, digits_10, _ = validate_indian_phone_with_country(phone)
    if not ok_ph:
        return False, 400, {"message": digits_10}

    raw_code = (admin_code or "").strip()
    if raw_code:
        ok_code, clean_code = validate_admin_code(raw_code)
        if not ok_code:
            return False, 400, {"message": clean_code}
    else:
        clean_code = f"ADM-{secrets.token_hex(3).upper()}"

    ok_pw, pw_msg = validate_admin_password(password, confirm_password)
    if not ok_pw:
        return False, 400, {"message": pw_msg}

    dup = fetch_one(
        "SELECT admin_id FROM Admins WHERE admin_code = ? OR username = ? OR mobile = ? OR LOWER(email) = LOWER(?)",
        (clean_code, clean_code.lower(), digits_10, clean_email),
        db_path=db_path,
    )
    if dup is not None:
        return False, 409, {"message": "An administrator with this Admin ID, Email ID, or Phone Number already exists."}

    now_ep = int(now_epoch if now_epoch is not None else time.time())
    clean_invite = (invitation_code or "").strip()
    approval_status = "Pending Approval"
    assigned_role = "admin"
    invited_by_id: Optional[int] = None
    inv_row_to_consume: Optional[int] = None

    setup_key = get_env("ADMIN_SETUP_KEY")
    if clean_invite:
        inv_hash = _hash_invitation_code(clean_invite)
        inv = fetch_one(
            """
            SELECT * FROM Admin_Invitations
            WHERE code_hash = ? AND LOWER(invited_email) = LOWER(?) AND is_used = 0 AND expires_epoch >= ?
            """,
            (inv_hash, clean_email, now_ep),
            db_path=db_path,
        )
        if inv is not None:
            approval_status = "Approved"
            assigned_role = inv["target_role"]
            invited_by_id = inv["created_by_admin_id"]
            inv_row_to_consume = int(inv["invitation_id"])
        elif setup_key and hmac.compare_digest(clean_invite, setup_key):
            approval_status = "Approved"
        else:
            return False, 403, {"message": "Invalid, expired, or email-mismatched Super-Admin Invitation Code."}

    pw_hash = hash_password_bcrypt(password)
    with transaction(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO Admins (
                admin_code, full_name, username, mobile, email, password_hash,
                role, email_verified, phone_verified, approval_status, invited_by_admin_id, is_active
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, 1, ?, ?, 1)
            """,
            (
                clean_code,
                clean_name,
                clean_code.lower(),
                digits_10,
                clean_email,
                pw_hash,
                assigned_role,
                approval_status,
                invited_by_id,
            ),
        )
        new_admin_id = int(cur.lastrowid)
        if inv_row_to_consume is not None:
            conn.execute(
                "UPDATE Admin_Invitations SET is_used = 1, used_by_admin_id = ? WHERE invitation_id = ?",
                (new_admin_id, inv_row_to_consume),
            )

    log_activity(
        actor_id=new_admin_id,
        actor_role="admin",
        actor_name=clean_name,
        activity_type="Admin Registration",
        description=f"Registered Admin '{clean_code}' ({clean_email}) with status '{approval_status}'.",
        db_path=db_path,
    )
    created = fetch_one("SELECT * FROM Admins WHERE admin_id = ?", (new_admin_id,), db_path=db_path)
    out = sanitize_user_for_display(created or {})
    out["admin_role"] = assigned_role
    out["role"] = "admin"

    msg = (
        f"Admin '{clean_code}' registered and approved via invitation! You can now Sign In."
        if approval_status == "Approved"
        else f"Admin '{clean_code}' registered! Status is Pending Approval — an authorized Super-Admin must approve your account before Sign In."
    )
    return True, 201, {"message": msg, "approval_status": approval_status, "admin": out}


def reset_admin_password_direct(
    full_name: str,
    phone: str,
    email: str,
    new_password: str,
    confirm_password: str,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, int, dict[str, Any]]:
    """Verify Admin Name + Registered Email + +91 Phone Number and update bcrypt password cleanly (no OTP)."""
    ok_name, clean_name = validate_name(full_name, "Full Name")
    if not ok_name:
        return False, 400, {"message": clean_name}

    ok_em, clean_email = validate_email(email)
    if not ok_em:
        return False, 400, {"message": clean_email}

    ok_ph, phone_10, _ = validate_indian_phone_with_country(phone)
    if not ok_ph:
        return False, 400, {"message": phone_10}

    ok_pw, pw_msg = validate_admin_password(new_password, confirm_password)
    if not ok_pw:
        return False, 400, {"message": pw_msg}

    admin_row = _find_admin_by_identity(clean_name, phone_10, clean_email, db_path=db_path)
    if admin_row is None or not admin_row["is_active"] or admin_row.get("approval_status", "Approved") != "Approved":
        return False, 404, {"message": "No active approved administrator account matches this Name, Email ID, and Phone Number."}

    new_hash = hash_password_bcrypt(new_password)
    with transaction(db_path) as conn:
        conn.execute(
            "UPDATE Admins SET password_hash = ? WHERE admin_id = ?",
            (new_hash, admin_row["admin_id"]),
        )
        conn.execute(
            "UPDATE Admin_Sessions SET is_revoked = 1, revoked_at = datetime('now', 'localtime') WHERE admin_id = ? AND is_revoked = 0",
            (admin_row["admin_id"],),
        )

    log_activity(
        actor_id=admin_row["admin_id"],
        actor_role="admin",
        actor_name=admin_row["full_name"],
        activity_type="Admin Password Reset",
        description="Administrator password reset via verified Name, Email ID & +91 Phone Number.",
        db_path=db_path,
    )
    return True, 200, {"message": "Administrator password updated successfully. You can now sign in with your new password."}
