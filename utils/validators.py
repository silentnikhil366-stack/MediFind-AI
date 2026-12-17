"""Input validation helpers for MediFind AI."""

from datetime import date, datetime
import re
from typing import Optional, Tuple


def validate_name(name: str, label: str = "Name") -> Tuple[bool, str]:
    """Validate a person or entity display name."""
    cleaned = (name or "").strip()
    if len(cleaned) < 2:
        return False, f"{label} must be at least 2 characters long."
    if len(cleaned) > 120:
        return False, f"{label} must not exceed 120 characters."
    return True, cleaned


def normalize_mobile(mobile: str) -> str:
    """Strip spaces, dashes, and optional +91 prefix from mobile numbers."""
    digits = re.sub(r"[\s\-()]+", "", (mobile or "").strip())
    if digits.startswith("+91") and len(digits) == 13:
        digits = digits[3:]
    elif digits.startswith("91") and len(digits) == 12:
        digits = digits[2:]
    return digits


def validate_mobile(mobile: str) -> Tuple[bool, str]:
    """Validate a 10-digit Indian mobile number."""
    cleaned = normalize_mobile(mobile)
    if not re.fullmatch(r"[6-9]\d{9}", cleaned):
        return False, "Enter a valid 10-digit Indian mobile number (starting with 6-9)."
    return True, cleaned


def validate_password(password: str, confirm_password: Optional[str] = None) -> Tuple[bool, str]:
    """Validate password strength and confirmation match."""
    if not password or len(password) < 6:
        return False, "Password must be at least 6 characters long."
    if len(password) > 128:
        return False, "Password is too long."
    if confirm_password is not None and password != confirm_password:
        return False, "Passwords do not match."
    return True, ""


def validate_coordinates(lat: float, lon: float) -> Tuple[bool, str]:
    """Validate geographic latitude and longitude bounds."""
    try:
        lat_f = float(lat)
        lon_f = float(lon)
    except (TypeError, ValueError):
        return False, "Latitude and longitude must be valid numbers."
    if not (-90.0 <= lat_f <= 90.0 and -180.0 <= lon_f <= 180.0):
        return False, "Coordinates are out of valid geographic range."
    return True, ""


def validate_expiry_date(expiry_str: str) -> Tuple[bool, str]:
    """Validate YYYY-MM-DD expiry date string."""
    cleaned = (expiry_str or "").strip()
    try:
        datetime.strptime(cleaned, "%Y-%m-%d")
        return True, cleaned
    except ValueError:
        return False, "Expiry date must follow YYYY-MM-DD format."


def validate_inventory_fields(
    medicine_name: str,
    strength: str,
    dosage_form: str,
    expiry_date: str,
    quantity: int,
    price: float,
    min_stock_level: int,
) -> Tuple[bool, str]:
    """Validate required fields before creating or updating inventory."""
    if not (medicine_name or "").strip():
        return False, "Medicine name is required."
    if not (strength or "").strip():
        return False, "Medicine strength is required (e.g., 500 mg)."
    if not (dosage_form or "").strip():
        return False, "Dosage form is required (e.g., Tablet, Syrup)."
    ok_exp, exp_msg = validate_expiry_date(expiry_date)
    if not ok_exp:
        return False, exp_msg
    try:
        qty_i = int(quantity)
        min_i = int(min_stock_level)
        price_f = float(price)
    except (TypeError, ValueError):
        return False, "Quantity, minimum stock level, and price must be numeric."
    if qty_i < 0:
        return False, "Quantity cannot be negative."
    if min_i < 0:
        return False, "Minimum stock level cannot be negative."
    if price_f < 0:
        return False, "Price cannot be negative."
    return True, ""


def is_expired(expiry_date: str, reference_date: Optional[date] = None) -> bool:
    """Return True when the given YYYY-MM-DD expiry date is strictly before reference_date."""
    ref = reference_date or date.today()
    try:
        exp = datetime.strptime(expiry_date, "%Y-%m-%d").date()
        return exp < ref
    except ValueError:
        return False


def validate_indian_phone_with_country(phone: str) -> Tuple[bool, str, str]:
    """Validate Indian 10-digit mobile (+91 optional) and return (ok, digits_10_or_err, e164_or_empty)."""
    ok, result = validate_mobile(phone)
    if not ok:
        return False, "Enter a valid Indian mobile number with +91 and 10 digits (starting with 6-9).", ""
    return True, result, f"+91{result}"


def validate_email(email: str) -> Tuple[bool, str]:
    """Validate and normalize an administrator email address."""
    cleaned = (email or "").strip().lower()
    if not cleaned or len(cleaned) > 160:
        return False, "Enter a valid administrator email address."
    if not re.fullmatch(r"[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}", cleaned):
        return False, "Enter a valid email ID format (e.g., admin@domain.com)."
    return True, cleaned


def validate_otp_code(otp: str) -> Tuple[bool, str]:
    """Validate a 6-digit numeric OTP code."""
    cleaned = re.sub(r"\s+", "", (otp or "").strip())
    if not re.fullmatch(r"\d{6}", cleaned):
        return False, "Enter the 6-digit numeric OTP code."
    return True, cleaned


def validate_admin_code(admin_code: str) -> Tuple[bool, str]:
    """Validate an Admin ID string (e.g., ADM-2026-01)."""
    cleaned = (admin_code or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9_\-]{2,31}", cleaned):
        return False, "Admin ID must be 3–32 characters (letters, digits, '-' or '_')."
    return True, cleaned


def evaluate_admin_password_strength(password: str) -> dict[str, object]:
    """Evaluate strong admin password rules (>=8 chars, upper, lower, digit, special) and return strength score/label."""
    pw = password or ""
    checks = {
        "length_8": len(pw) >= 8,
        "uppercase": bool(re.search(r"[A-Z]", pw)),
        "lowercase": bool(re.search(r"[a-z]", pw)),
        "digit": bool(re.search(r"\d", pw)),
        "special": bool(re.search(r"[^A-Za-z0-9\s]", pw)),
    }
    score = sum(1 for ok in checks.values() if ok)
    errors: list[str] = []
    if not checks["length_8"]:
        errors.append("at least 8 characters")
    if not checks["uppercase"]:
        errors.append("an uppercase letter (A-Z)")
    if not checks["lowercase"]:
        errors.append("a lowercase letter (a-z)")
    if not checks["digit"]:
        errors.append("a number (0-9)")
    if not checks["special"]:
        errors.append("a special character (!@#$...)")

    label = "Weak" if score <= 2 else "Fair" if score == 3 else "Good" if score == 4 else "Strong"
    return {
        "score": score,
        "max_score": 5,
        "label": label,
        "checks": checks,
        "is_valid": score == 5 and len(pw) <= 128,
        "errors": errors,
    }


def validate_admin_password(password: str, confirm_password: Optional[str] = None) -> Tuple[bool, str]:
    """Validate strong Admin password policy and confirmation match."""
    if not password:
        return False, "Password is required."
    if len(password) > 128:
        return False, "Password is too long (maximum 128 characters)."
    res = evaluate_admin_password_strength(password)
    if not res["is_valid"]:
        missing = ", ".join(res["errors"])  # type: ignore[arg-type]
        return False, f"Password must contain {missing}."
    if confirm_password is not None and password != confirm_password:
        return False, "Password and Confirm Password do not match."
    return True, ""
