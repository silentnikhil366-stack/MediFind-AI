"""Authentication workflows for Customers, Pharmacy Owners, and Admins."""

from pathlib import Path
from typing import Any, Optional, Tuple

from authentication.security import hash_password, sanitize_user_for_display, verify_password
from database.db import fetch_one, transaction
from utils.helpers import log_activity
from utils.validators import validate_mobile, validate_name, validate_password


def register_user(
    full_name: str,
    mobile: str,
    password: str,
    confirm_password: str,
    role: str,
    otp_verified: bool,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, str, Optional[dict[str, Any]]]:
    """Register a new customer or pharmacy owner after DEMO OTP verification."""
    if role not in ("customer", "pharmacy_owner"):
        return False, "Invalid account role. Administrators cannot self-register.", None

    if not otp_verified:
        return False, "Please verify the DEMO OTP before creating an account.", None

    ok_name, clean_name = validate_name(full_name, "Full name")
    if not ok_name:
        return False, clean_name, None

    ok_mob, clean_mobile = validate_mobile(mobile)
    if not ok_mob:
        return False, clean_mobile, None

    ok_pw, pw_msg = validate_password(password, confirm_password)
    if not ok_pw:
        return False, pw_msg, None

    existing = fetch_one("SELECT user_id FROM Users WHERE mobile = ?", (clean_mobile,), db_path=db_path)
    if existing is not None:
        return False, "An account with this mobile number already exists.", None

    pw_hash = hash_password(password)
    with transaction(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO Users (full_name, mobile, password_hash, role, is_active, is_demo_data)
            VALUES (?, ?, ?, ?, 1, 0)
            """,
            (clean_name, clean_mobile, pw_hash, role),
        )
        new_id = int(cur.lastrowid)

    activity_type = "Customer Registration" if role == "customer" else "Pharmacy Owner Registration"
    log_activity(
        actor_id=new_id,
        actor_role=role,
        actor_name=clean_name,
        activity_type=activity_type,
        description=f"Registered new {role.replace('_', ' ')} account (mobile ending {clean_mobile[-4:]}).",
        db_path=db_path,
    )

    user_record = fetch_one("SELECT * FROM Users WHERE user_id = ?", (new_id,), db_path=db_path)
    return True, "Account created successfully! Please log in.", sanitize_user_for_display(user_record or {})


def login_user(
    mobile: str,
    password: str,
    expected_role: str,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, str, Optional[dict[str, Any]]]:
    """Authenticate a customer or pharmacy owner against their expected role."""
    if expected_role not in ("customer", "pharmacy_owner"):
        return False, "Invalid login portal selected.", None

    ok_mob, clean_mobile = validate_mobile(mobile)
    if not ok_mob:
        return False, clean_mobile, None

    if not password:
        return False, "Password is required.", None

    user_row = fetch_one("SELECT * FROM Users WHERE mobile = ?", (clean_mobile,), db_path=db_path)
    if user_row is None or not verify_password(password, user_row["password_hash"]):
        return False, "Invalid mobile number or password.", None

    if user_row["role"] != expected_role:
        return (
            False,
            f"Access denied: this mobile number is registered as '{user_row['role'].replace('_', ' ').title()}', not '{expected_role.replace('_', ' ').title()}'.",
            None,
        )

    if not user_row["is_active"]:
        return False, "This account has been deactivated by an administrator.", None

    log_activity(
        actor_id=user_row["user_id"],
        actor_role=user_row["role"],
        actor_name=user_row["full_name"],
        activity_type="Login Activity",
        description=f"{user_row['role'].replace('_', ' ').title()} logged in.",
        db_path=db_path,
    )
    return True, "Login successful.", sanitize_user_for_display(user_row)


def login_admin(
    identifier: str,
    password: str,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, str, Optional[dict[str, Any]]]:
    """Authenticate an administrator by username or mobile number."""
    clean_id = (identifier or "").strip()
    if not clean_id or not password:
        return False, "Admin username/mobile and password are required.", None

    admin_row = fetch_one(
        "SELECT * FROM Admins WHERE username = ? OR mobile = ?",
        (clean_id, clean_id),
        db_path=db_path,
    )
    if admin_row is None or not verify_password(password, admin_row["password_hash"]):
        return False, "Invalid administrator credentials.", None

    if not admin_row["is_active"]:
        return False, "Administrator account is inactive.", None

    with transaction(db_path) as conn:
        conn.execute(
            "UPDATE Admins SET last_login_at = datetime('now', 'localtime') WHERE admin_id = ?",
            (admin_row["admin_id"],),
        )

    log_activity(
        actor_id=admin_row["admin_id"],
        actor_role="admin",
        actor_name=admin_row["full_name"],
        activity_type="Login Activity",
        description="Administrator signed into Central Platform Control.",
        db_path=db_path,
    )
    sanitized = sanitize_user_for_display(admin_row)
    sanitized["admin_role"] = admin_row.get("role", "admin")
    sanitized["role"] = "admin"
    sanitized["user_id"] = admin_row["admin_id"]
    return True, "Administrator login successful.", sanitized


def change_user_password(
    user_id: int,
    current_password: str,
    new_password: str,
    confirm_password: str,
    is_admin: bool = False,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, str]:
    """Verify current password and update to a new hashed password."""
    table = "Admins" if is_admin else "Users"
    id_col = "admin_id" if is_admin else "user_id"
    record = fetch_one(f"SELECT * FROM {table} WHERE {id_col} = ?", (user_id,), db_path=db_path)
    if record is None:
        return False, "Account not found."

    if not verify_password(current_password, record["password_hash"]):
        return False, "Current password is incorrect."

    ok_pw, pw_msg = validate_password(new_password, confirm_password)
    if not ok_pw:
        return False, pw_msg

    new_hash = hash_password(new_password)
    with transaction(db_path) as conn:
        if is_admin:
            conn.execute("UPDATE Admins SET password_hash = ? WHERE admin_id = ?", (new_hash, user_id))
        else:
            conn.execute(
                "UPDATE Users SET password_hash = ?, updated_at = datetime('now', 'localtime') WHERE user_id = ?",
                (new_hash, user_id),
            )

    log_activity(
        actor_id=user_id,
        actor_role="admin" if is_admin else record["role"],
        actor_name=record["full_name"],
        activity_type="Password Update",
        description="Account password updated.",
        db_path=db_path,
    )
    return True, "Password updated successfully."


def refresh_session_user(session_user: Optional[dict[str, Any]], db_path: Optional[str | Path] = None) -> Optional[dict[str, Any]]:
    """Re-verify that the logged-in user/admin still exists and remains active."""
    if not session_user:
        return None
    role = session_user.get("role")
    if role == "admin":
        admin_row = fetch_one("SELECT * FROM Admins WHERE admin_id = ?", (session_user.get("admin_id"),), db_path=db_path)
        if not admin_row or not admin_row["is_active"] or admin_row.get("approval_status", "Approved") != "Approved":
            return None
        sanitized = sanitize_user_for_display(admin_row)
        sanitized["admin_role"] = admin_row.get("role", "admin")
        sanitized["role"] = "admin"
        sanitized["user_id"] = admin_row["admin_id"]
        return sanitized
    if role in ("customer", "pharmacy_owner"):
        user_row = fetch_one("SELECT * FROM Users WHERE user_id = ?", (session_user.get("user_id"),), db_path=db_path)
        if not user_row or not user_row["is_active"]:
            return None
        return sanitize_user_for_display(user_row)
    return None
