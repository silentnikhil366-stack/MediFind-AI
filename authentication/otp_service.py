"""Real-time 6-digit OTP generation, salted HMAC hashing, SMTP email & SMS gateway delivery."""

from email.message import EmailMessage
import hashlib
import hmac
from pathlib import Path
import secrets
import smtplib
import ssl
from typing import Any, Callable, Optional, Tuple

import requests

from utils.config import get_env, get_env_bool, get_env_int, get_otp_secret


def generate_secure_otp() -> str:
    """Generate a cryptographically random 6-digit OTP string."""
    return f"{secrets.randbelow(900000) + 100000}"


def hash_otp(otp_code: str, salt: str) -> str:
    """Compute keyed HMAC-SHA256 hash of salted OTP (never store plaintext OTPs)."""
    secret_key = get_otp_secret().encode("utf-8")
    payload = f"{salt}:{otp_code}".encode("utf-8")
    return hmac.new(secret_key, payload, hashlib.sha256).hexdigest()


def verify_otp_hash(otp_code: str, salt: str, expected_hash: str) -> bool:
    """Constant-time verification of entered OTP against salted HMAC-SHA256 hash."""
    if not otp_code or not salt or not expected_hash:
        return False
    actual_hash = hash_otp(otp_code, salt)
    return hmac.compare_digest(actual_hash, expected_hash)


_PLACEHOLDER_PREFIXES = (
    "your_",
    "yourgmail@",
    "example@",
    "acxxxxxxxx",
    "+1xxxxxxxx",
    "replace_with",
    "<your",
)


def _is_unset_or_placeholder(val: str) -> bool:
    """Detect blank values or unedited sample placeholders copied from templates."""
    v = (val or "").strip()
    if not v:
        return True
    vl = v.lower()
    if vl in {"yourgmail@gmail.com", "changeme", "todo"}:
        return True
    if any(vl.startswith(p) for p in _PLACEHOLDER_PREFIXES):
        return True
    if len(v) >= 8 and set(v.lower().lstrip("+ac1")) == {"x"}:
        return True
    return False


def get_smtp_missing_vars() -> list[str]:
    """Return list of missing or placeholder environment variable names required for SMTP email OTP."""
    required = ["SMTP_HOST", "SMTP_USERNAME", "SMTP_PASSWORD"]
    missing = [var for var in required if _is_unset_or_placeholder(get_env(var))]
    from_val = get_env("SMTP_FROM_EMAIL") or get_env("SMTP_USERNAME")
    if _is_unset_or_placeholder(from_val):
        missing.append("SMTP_FROM_EMAIL")
    return missing


def get_sms_missing_vars() -> list[str]:
    """Return list of missing or placeholder environment variable names required for the active SMS provider."""
    provider = (get_env("SMS_PROVIDER", "twilio") or "twilio").lower()
    if provider == "twilio":
        missing = [v for v in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN") if _is_unset_or_placeholder(get_env(v))]
        sender_ok = not _is_unset_or_placeholder(get_env("TWILIO_FROM_NUMBER")) or not _is_unset_or_placeholder(
            get_env("TWILIO_MESSAGING_SERVICE_SID")
        )
        if not sender_ok:
            missing.append("TWILIO_FROM_NUMBER")
        return missing
    if provider == "fast2sms":
        return [] if not _is_unset_or_placeholder(get_env("FAST2SMS_API_KEY")) else ["FAST2SMS_API_KEY"]
    if provider == "msg91":
        return [v for v in ("MSG91_AUTH_KEY", "MSG91_TEMPLATE_ID") if _is_unset_or_placeholder(get_env(v))]
    return ["SMS_PROVIDER"]


def get_otp_provider_status() -> dict[str, Any]:
    """Return non-secret configuration readiness for Email SMTP and SMS OTP providers."""
    email_missing = get_smtp_missing_vars()
    sms_missing = get_sms_missing_vars()
    sms_provider = (get_env("SMS_PROVIDER", "twilio") or "twilio").lower()
    return {
        "email_configured": len(email_missing) == 0,
        "email_missing_vars": email_missing,
        "sms_configured": len(sms_missing) == 0,
        "sms_provider": sms_provider,
        "sms_missing_vars": sms_missing,
    }


def send_email_otp(
    recipient_email: str,
    otp_code: str,
    purpose: str = "Admin Login",
    expiry_minutes: int = 5,
    transport: Optional[Callable[[str, str, str], None]] = None,
) -> Tuple[bool, str, list[str]]:
    """Send a real OTP via SMTP email (never fakes success when SMTP credentials are absent)."""
    subject = f"Medical Connect with AI (MediFind AI) — {purpose} Verification OTP"
    text_body = (
        f"Hello Administrator,\n\n"
        f"Your 6-digit verification code for {purpose} is: {otp_code}\n\n"
        f"This code expires in {expiry_minutes} minutes and can only be used once.\n"
        f"Never share this code with anyone.\n"
    )
    html_body = (
        f'<div style="font-family:Inter,Arial,sans-serif;max-width:520px;margin:auto;padding:24px;'
        f'border:1px solid #dbeafe;border-radius:14px;background:#ffffff;color:#0f172a;">'
        f'<h2 style="color:#0e5cd6;margin-top:0;">Medical Connect with AI &middot; Admin Security</h2>'
        f'<p>Use the one-time verification code below for <b>{purpose}</b>:</p>'
        f'<div style="font-size:28px;font-weight:800;letter-spacing:6px;color:#0d9488;'
        f'background:#f0f9ff;padding:14px 20px;border-radius:10px;text-align:center;margin:16px 0;">{otp_code}</div>'
        f'<p style="color:#475569;font-size:13px;">Valid for <b>{expiry_minutes} minutes</b>. Single-use only. '
        f'Do not share this OTP with anyone.</p></div>'
    )

    if transport is not None:
        try:
            transport(recipient_email, subject, otp_code)
            return True, f"Email OTP dispatched to {recipient_email}.", []
        except Exception as exc:
            return False, f"Email delivery failed: {exc}", []

    missing = get_smtp_missing_vars()
    if missing:
        return (
            False,
            f"Email OTP not sent — missing SMTP configuration: {', '.join(missing)}.",
            missing,
        )

    host = get_env("SMTP_HOST")
    port = get_env_int("SMTP_PORT", 587)
    username = get_env("SMTP_USERNAME")
    password = get_env("SMTP_PASSWORD")
    if "gmail" in host.lower() and len(password.replace(" ", "")) == 16:
        password = password.replace(" ", "")
    from_email = get_env("SMTP_FROM_EMAIL") or username
    use_ssl = get_env_bool("SMTP_USE_SSL", False) or port == 465
    use_tls = get_env_bool("SMTP_USE_TLS", True) and not use_ssl

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = from_email
    msg["To"] = recipient_email
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")

    try:
        context = ssl.create_default_context()
        if use_ssl:
            with smtplib.SMTP_SSL(host, port, timeout=12, context=context) as server:
                server.login(username, password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=12) as server:
                server.ehlo()
                if use_tls:
                    server.starttls(context=context)
                    server.ehlo()
                server.login(username, password)
                server.send_message(msg)
        return True, f"Email OTP sent to {recipient_email}.", []
    except smtplib.SMTPAuthenticationError:
        return (
            False,
            "SMTP authentication rejected. For Gmail, verify SMTP_USERNAME and use a 16-character Google App Password (not your regular Gmail password).",
            [],
        )
    except smtplib.SMTPServerDisconnected:
        return (
            False,
            "SMTP server closed the connection during login. Check SMTP_USERNAME, SMTP_PASSWORD (16-char App Password for Gmail), and port/TLS settings in .env.",
            [],
        )
    except Exception as exc:
        return False, f"SMTP email delivery error: {exc}", []


def send_sms_otp(
    phone_e164: str,
    otp_code: str,
    purpose: str = "Admin Login",
    expiry_minutes: int = 5,
    transport: Optional[Callable[[str, str], None]] = None,
) -> Tuple[bool, str, list[str]]:
    """Send a real SMS OTP via Twilio, Fast2SMS, or MSG91 (never fakes delivery)."""
    if transport is not None:
        try:
            transport(phone_e164, otp_code)
            return True, f"SMS OTP dispatched to {phone_e164}.", []
        except Exception as exc:
            return False, f"SMS delivery failed: {exc}", []

    provider = (get_env("SMS_PROVIDER", "twilio") or "twilio").lower()
    missing = get_sms_missing_vars()
    if missing:
        return (
            False,
            f"SMS OTP not sent ({provider}) — missing configuration: {', '.join(missing)}.",
            missing,
        )

    sms_text = (
        f"Medical Connect with AI (MediFind AI): Your {purpose} OTP is {otp_code}. "
        f"Expires in {expiry_minutes} min. Do not share."
    )

    try:
        if provider == "twilio":
            sid = get_env("TWILIO_ACCOUNT_SID")
            token = get_env("TWILIO_AUTH_TOKEN")
            from_num = get_env("TWILIO_FROM_NUMBER")
            msg_svc = get_env("TWILIO_MESSAGING_SERVICE_SID")
            payload: dict[str, str] = {"To": phone_e164, "Body": sms_text}
            if msg_svc:
                payload["MessagingServiceSid"] = msg_svc
            else:
                payload["From"] = from_num
            resp = requests.post(
                f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
                data=payload,
                auth=(sid, token),
                timeout=12,
            )
            if resp.status_code not in (200, 201):
                return False, f"Twilio SMS gateway error ({resp.status_code}): {resp.text[:160]}", []
            return True, f"SMS OTP sent via Twilio to {phone_e164}.", []

        if provider == "fast2sms":
            api_key = get_env("FAST2SMS_API_KEY")
            route = get_env("FAST2SMS_ROUTE", "q")
            sender_id = get_env("FAST2SMS_SENDER_ID", "TXTIND")
            digits_10 = phone_e164[-10:]
            resp = requests.post(
                "https://www.fast2sms.com/dev/bulkV2",
                headers={"authorization": api_key, "Content-Type": "application/json"},
                json={
                    "route": route,
                    "sender_id": sender_id,
                    "message": sms_text,
                    "variables_values": otp_code,
                    "numbers": digits_10,
                },
                timeout=12,
            )
            if resp.status_code != 200:
                return False, f"Fast2SMS gateway error ({resp.status_code}).", []
            return True, f"SMS OTP sent via Fast2SMS to {phone_e164}.", []

        if provider == "msg91":
            auth_key = get_env("MSG91_AUTH_KEY")
            template_id = get_env("MSG91_TEMPLATE_ID")
            mobile_no = phone_e164.lstrip("+")
            resp = requests.post(
                "https://control.msg91.com/api/v5/otp",
                headers={"authkey": auth_key, "Content-Type": "application/json"},
                json={"template_id": template_id, "mobile": mobile_no, "otp": otp_code},
                timeout=12,
            )
            if resp.status_code not in (200, 201):
                return False, f"MSG91 gateway error ({resp.status_code}).", []
            return True, f"SMS OTP sent via MSG91 to {phone_e164}.", []

        return False, f"Unsupported SMS_PROVIDER '{provider}'.", ["SMS_PROVIDER"]
    except Exception as exc:
        return False, f"SMS delivery error: {exc}", []
