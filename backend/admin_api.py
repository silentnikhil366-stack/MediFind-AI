"""Admin Authentication, OTP (SMS/Email), Password Reset & Protected Routes REST API (Starlette ASGI)."""

import asyncio
import json
from typing import Any, Optional

from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from admin.dashboard import get_admin_overview_metrics
from authentication.admin_auth import (
    authenticate_admin_by_email_with_otp,
    authenticate_admin_direct,
    authenticate_admin_with_otp,
    create_super_admin_invitation,
    get_pending_admin_registrations,
    register_admin_account,
    register_admin_direct,
    request_admin_login_otp_by_email,
    request_admin_otp,
    request_forgot_password_otp_by_email,
    request_registration_otp,
    reset_admin_password_by_email_with_otp,
    reset_admin_password_direct,
    reset_admin_password_with_otp,
    revoke_admin_jwt,
    setup_admin_account,
    update_admin_approval_status,
    verify_admin_jwt,
    verify_admin_otp,
    verify_registration_otp,
)
from authentication.otp_service import get_otp_provider_status
from database.db import DatabaseConnectionError, fetch_all, validate_db_connection
from database.sample_data import seed_demo_data
from database.schema import init_db
from utils.config import get_cors_origins, get_env, get_env_bool, load_dotenv_file


class SecurityHeadersAndHttpsMiddleware(BaseHTTPMiddleware):
    """Apply strict security headers, DB recovery/error handling & optional HTTPS enforcement."""

    async def dispatch(self, request: Request, call_next):
        enforce_https = get_env_bool("ENFORCE_HTTPS", False)
        host = (request.headers.get("host") or request.url.hostname or "").split(":")[0].lower()
        proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http").lower()
        if enforce_https and host not in ("localhost", "127.0.0.1", "testserver") and proto != "https":
            return JSONResponse({"message": "HTTPS is required in production."}, status_code=403)

        if getattr(request.app.state, "db_init_error", None) and request.url.path not in ("/api/health", "/api/db/health"):
            try:
                load_dotenv_file()
                init_db()
                seed_demo_data()
                request.app.state.db_init_error = None
            except DatabaseConnectionError as exc:
                request.app.state.db_init_error = str(exc)
                return JSONResponse(
                    {"status": "error", "message": str(exc)},
                    status_code=503,
                )

        try:
            response = await call_next(request)
        except DatabaseConnectionError as exc:
            return JSONResponse({"status": "error", "message": str(exc)}, status_code=503)

        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        if proto == "https":
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response


def _client_id(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "local"


def _extract_bearer(request: Request) -> str:
    auth = request.headers.get("authorization", "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


async def _json_body(request: Request) -> tuple[bool, dict[str, Any]]:
    try:
        raw = await request.body()
        if not raw:
            return True, {}
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            return False, {}
        return True, data
    except Exception:
        return False, {}


def _require_admin_jwt(request: Request) -> tuple[Optional[dict[str, Any]], Optional[JSONResponse]]:
    token = _extract_bearer(request)
    ok, msg, admin_user = verify_admin_jwt(token)
    if not ok or admin_user is None:
        code = 403 if "Forbidden" in msg else 401
        return None, JSONResponse({"message": msg}, status_code=code)
    return admin_user, None


async def health_endpoint(request: Request) -> JSONResponse:
    """Return API status, primary database health, and optional OTP provider readiness."""
    db_info = validate_db_connection()
    if db_info.get("connected") and getattr(request.app.state, "db_init_error", None):
        try:
            init_db()
            seed_demo_data()
            request.app.state.db_init_error = None
        except DatabaseConnectionError as exc:
            db_info = {"connected": False, "backend": db_info.get("backend", "mysql"), "error": str(exc)}
    status = get_otp_provider_status()
    return JSONResponse(
        {
            "status": "ok" if db_info.get("connected") else "degraded",
            "service": "Medical Connect with AI — Backend REST API",
            "database": db_info,
            "providers": status,
        }
    )


async def admin_setup_endpoint(request: Request) -> JSONResponse:
    """Authorized admin account provisioning endpoint (requires ADMIN_SETUP_KEY header or Admin JWT)."""
    ok_json, body = await _json_body(request)
    if not ok_json:
        return JSONResponse({"message": "Invalid JSON payload."}, status_code=400)

    actor_admin = None
    if _extract_bearer(request):
        _, _, actor_admin = verify_admin_jwt(_extract_bearer(request))
    setup_key = request.headers.get("x-admin-setup-key", "") or str(body.get("setup_key", ""))

    ok, msg, created = setup_admin_account(
        full_name=str(body.get("full_name", "")),
        username=str(body.get("username", "")),
        phone=str(body.get("phone", "")),
        email=str(body.get("email", "")),
        password=str(body.get("password", "")),
        confirm_password=str(body.get("confirm_password", "")),
        setup_key=setup_key,
        actor_admin=actor_admin,
    )
    if not ok:
        status = 403 if "Unauthorized" in msg else 400
        return JSONResponse({"message": msg}, status_code=status)
    return JSONResponse({"message": msg, "admin": created}, status_code=201)


async def _handle_otp_request(request: Request, channel_mode: str, forced_purpose: Optional[str] = None) -> JSONResponse:
    ok_json, body = await _json_body(request)
    if not ok_json:
        return JSONResponse({"message": "Invalid JSON payload."}, status_code=400)

    purpose = forced_purpose or str(body.get("purpose", "login"))
    ok, status_code, payload = request_admin_otp(
        phone=str(body.get("phone", "")),
        email=str(body.get("email", "")),
        purpose=purpose,
        channel_mode=channel_mode,
        client_id=_client_id(request),
    )
    return JSONResponse(payload, status_code=status_code)


async def otp_generate_endpoint(request: Request) -> JSONResponse:
    """Generate and send 6-digit OTP via SMS & Email."""
    return await _handle_otp_request(request, channel_mode="both")


async def sms_otp_endpoint(request: Request) -> JSONResponse:
    """Dedicated SMS OTP endpoint."""
    return await _handle_otp_request(request, channel_mode="sms")


async def email_otp_endpoint(request: Request) -> JSONResponse:
    """Dedicated Email OTP endpoint."""
    return await _handle_otp_request(request, channel_mode="email")


async def otp_verify_endpoint(request: Request) -> JSONResponse:
    """Verify entered 6-digit OTP code."""
    ok_json, body = await _json_body(request)
    if not ok_json:
        return JSONResponse({"message": "Invalid JSON payload."}, status_code=400)
    try:
        challenge_id = int(body.get("challenge_id", 0))
    except (TypeError, ValueError):
        return JSONResponse({"message": "Valid challenge_id is required.", "verified": False}, status_code=400)

    ok, status_code, payload = verify_admin_otp(
        challenge_id=challenge_id,
        otp_code=str(body.get("otp", "")),
        purpose=str(body.get("purpose", "login")),
    )
    return JSONResponse(payload, status_code=status_code)


async def admin_login_endpoint(request: Request) -> JSONResponse:
    """Authenticate Admin with +91 phone, email, password, and verified OTP challenge; issue JWT."""
    ok_json, body = await _json_body(request)
    if not ok_json:
        return JSONResponse({"message": "Invalid JSON payload."}, status_code=400)
    try:
        challenge_id = int(body.get("challenge_id", 0))
    except (TypeError, ValueError):
        challenge_id = 0

    ok, status_code, payload = authenticate_admin_with_otp(
        phone=str(body.get("phone", "")),
        email=str(body.get("email", "")),
        password=str(body.get("password", "")),
        challenge_id=challenge_id,
        client_id=_client_id(request),
    )
    return JSONResponse(payload, status_code=status_code)


async def admin_login_direct_endpoint(request: Request) -> JSONResponse:
    """Authenticate Admin via Name, Email ID, +91 Phone Number, and Password (no OTP) and issue JWT."""
    ok_json, body = await _json_body(request)
    if not ok_json:
        return JSONResponse({"message": "Invalid JSON payload."}, status_code=400)
    ok, status_code, payload = authenticate_admin_direct(
        full_name=str(body.get("full_name", "")),
        phone=str(body.get("phone", "")),
        email=str(body.get("email", "")),
        password=str(body.get("password", "")),
        client_id=_client_id(request),
    )
    return JSONResponse(payload, status_code=status_code)


async def admin_register_direct_endpoint(request: Request) -> JSONResponse:
    """Register new Admin via Name, Email ID, +91 Phone Number, and Password (no OTP)."""
    ok_json, body = await _json_body(request)
    if not ok_json:
        return JSONResponse({"message": "Invalid JSON payload."}, status_code=400)
    ok, status_code, payload = register_admin_direct(
        full_name=str(body.get("full_name", "")),
        email=str(body.get("email", "")),
        phone=str(body.get("phone", "")),
        password=str(body.get("password", "")),
        confirm_password=str(body.get("confirm_password", "")),
        admin_code=str(body.get("admin_code", "")),
        invitation_code=str(body.get("invitation_code", "")),
    )
    return JSONResponse(payload, status_code=status_code)


async def forgot_password_direct_endpoint(request: Request) -> JSONResponse:
    """Reset Admin password directly via verified Name, Email ID, and +91 Phone Number (no OTP)."""
    ok_json, body = await _json_body(request)
    if not ok_json:
        return JSONResponse({"message": "Invalid JSON payload."}, status_code=400)
    ok, status_code, payload = reset_admin_password_direct(
        full_name=str(body.get("full_name", "")),
        phone=str(body.get("phone", "")),
        email=str(body.get("email", "")),
        new_password=str(body.get("new_password", "")),
        confirm_password=str(body.get("confirm_password", "")),
    )
    return JSONResponse(payload, status_code=status_code)


async def forgot_password_request_endpoint(request: Request) -> JSONResponse:
    """Send password-reset OTP to verified Admin (by email alone or phone + email)."""
    ok_json, body = await _json_body(request)
    if not ok_json:
        return JSONResponse({"message": "Invalid JSON payload."}, status_code=400)
    if body.get("phone"):
        ok, status_code, payload = request_admin_otp(
            phone=str(body.get("phone", "")),
            email=str(body.get("email", "")),
            purpose="password_reset",
            channel_mode="both",
            client_id=_client_id(request),
        )
        return JSONResponse(payload, status_code=status_code)
    ok, status_code, payload = request_forgot_password_otp_by_email(
        email=str(body.get("email", "")),
        client_id=_client_id(request),
    )
    return JSONResponse(payload, status_code=status_code)


async def forgot_password_reset_endpoint(request: Request) -> JSONResponse:
    """Reset Admin password after OTP verification (supports email-only or phone+email payloads)."""
    ok_json, body = await _json_body(request)
    if not ok_json:
        return JSONResponse({"message": "Invalid JSON payload."}, status_code=400)
    try:
        challenge_id = int(body.get("challenge_id", 0))
    except (TypeError, ValueError):
        challenge_id = 0

    if body.get("phone"):
        ok, status_code, payload = reset_admin_password_with_otp(
            phone=str(body.get("phone", "")),
            email=str(body.get("email", "")),
            challenge_id=challenge_id,
            new_password=str(body.get("new_password", "")),
            confirm_password=str(body.get("confirm_password", "")),
            otp_code=str(body.get("otp", "")) if body.get("otp") else None,
        )
        return JSONResponse(payload, status_code=status_code)

    ok, status_code, payload = reset_admin_password_by_email_with_otp(
        email=str(body.get("email", "")),
        challenge_id=challenge_id,
        new_password=str(body.get("new_password", "")),
        confirm_password=str(body.get("confirm_password", "")),
        otp_code=str(body.get("otp", "")) if body.get("otp") else None,
    )
    return JSONResponse(payload, status_code=status_code)


async def login_send_otp_by_email_endpoint(request: Request) -> JSONResponse:
    """Verify Registered Email ID + Password + Approved Status, then dispatch 6-digit OTP via Email & SMS."""
    ok_json, body = await _json_body(request)
    if not ok_json:
        return JSONResponse({"message": "Invalid JSON payload."}, status_code=400)
    ok, status_code, payload = request_admin_login_otp_by_email(
        email=str(body.get("email", "")),
        password=str(body.get("password", "")),
        client_id=_client_id(request),
    )
    return JSONResponse(payload, status_code=status_code)


async def login_complete_by_email_endpoint(request: Request) -> JSONResponse:
    """Complete Admin Login with Email + Password + Verified OTP challenge and issue HS256 JWT."""
    ok_json, body = await _json_body(request)
    if not ok_json:
        return JSONResponse({"message": "Invalid JSON payload."}, status_code=400)
    try:
        challenge_id = int(body.get("challenge_id", 0))
    except (TypeError, ValueError):
        challenge_id = 0
    ok, status_code, payload = authenticate_admin_by_email_with_otp(
        email=str(body.get("email", "")),
        password=str(body.get("password", "")),
        challenge_id=challenge_id,
        client_id=_client_id(request),
    )
    return JSONResponse(payload, status_code=status_code)


async def reg_send_otp_endpoint(request: Request, channel: str) -> JSONResponse:
    """Send 6-digit registration OTP to candidate's email or +91 phone number."""
    ok_json, body = await _json_body(request)
    if not ok_json:
        return JSONResponse({"message": "Invalid JSON payload."}, status_code=400)
    target = str(body.get("email", "")) if channel == "email" else str(body.get("phone", ""))
    ok, status_code, payload = request_registration_otp(
        channel=channel,
        target_value=target,
        client_id=_client_id(request),
    )
    return JSONResponse(payload, status_code=status_code)


async def reg_verify_otp_endpoint(request: Request, channel: str) -> JSONResponse:
    """Verify candidate's Email or +91 Phone registration OTP."""
    ok_json, body = await _json_body(request)
    if not ok_json:
        return JSONResponse({"message": "Invalid JSON payload."}, status_code=400)
    try:
        reg_otp_id = int(body.get("reg_otp_id", 0))
    except (TypeError, ValueError):
        reg_otp_id = 0
    target = str(body.get("email", "")) if channel == "email" else str(body.get("phone", ""))
    ok, status_code, payload = verify_registration_otp(
        channel=channel,
        reg_otp_id=reg_otp_id,
        target_value=target,
        otp_code=str(body.get("otp", "")),
    )
    return JSONResponse(payload, status_code=status_code)


async def reg_send_email_otp(request: Request) -> JSONResponse:
    return await reg_send_otp_endpoint(request, "email")


async def reg_verify_email_otp(request: Request) -> JSONResponse:
    return await reg_verify_otp_endpoint(request, "email")


async def reg_send_phone_otp(request: Request) -> JSONResponse:
    return await reg_send_otp_endpoint(request, "phone")


async def reg_verify_phone_otp(request: Request) -> JSONResponse:
    return await reg_verify_otp_endpoint(request, "phone")


async def admin_register_endpoint(request: Request) -> JSONResponse:
    """Register new Admin with strong bcrypt password, Email OTP, Phone OTP & Invitation/Super-Admin approval."""
    ok_json, body = await _json_body(request)
    if not ok_json:
        return JSONResponse({"message": "Invalid JSON payload."}, status_code=400)
    try:
        em_id = int(body.get("email_reg_otp_id", 0))
    except (TypeError, ValueError):
        em_id = 0
    try:
        ph_id = int(body.get("phone_reg_otp_id", 0))
    except (TypeError, ValueError):
        ph_id = 0

    ok, status_code, payload = register_admin_account(
        full_name=str(body.get("full_name", "")),
        admin_code=str(body.get("admin_code", "")),
        phone=str(body.get("phone", "")),
        email=str(body.get("email", "")),
        password=str(body.get("password", "")),
        confirm_password=str(body.get("confirm_password", "")),
        email_reg_otp_id=em_id,
        phone_reg_otp_id=ph_id,
        invitation_code=str(body.get("invitation_code", "")),
    )
    return JSONResponse(payload, status_code=status_code)


async def admin_create_invitation_endpoint(request: Request) -> JSONResponse:
    """Super-Admin protected route to create one-time Admin registration invitations."""
    admin_user, err_resp = _require_admin_jwt(request)
    if err_resp is not None:
        return err_resp
    ok_json, body = await _json_body(request)
    if not ok_json:
        return JSONResponse({"message": "Invalid JSON payload."}, status_code=400)
    ok, status_code, payload = create_super_admin_invitation(
        actor_admin=admin_user,
        invited_email=str(body.get("invited_email", "")),
        target_role=str(body.get("target_role", "admin")),
    )
    return JSONResponse(payload, status_code=status_code)


async def admin_pending_approvals_endpoint(request: Request) -> JSONResponse:
    """Super-Admin protected route listing Admin registrations & approval statuses."""
    admin_user, err_resp = _require_admin_jwt(request)
    if err_resp is not None:
        return err_resp
    if admin_user.get("admin_role") != "super_admin":
        return JSONResponse({"message": "Only a Super-Admin can manage Admin approvals."}, status_code=403)
    return JSONResponse({"admins": get_pending_admin_registrations()}, status_code=200)


async def admin_decide_approval_endpoint(request: Request) -> JSONResponse:
    """Super-Admin protected route to Approve or Reject a pending Admin registration."""
    admin_user, err_resp = _require_admin_jwt(request)
    if err_resp is not None:
        return err_resp
    ok_json, body = await _json_body(request)
    if not ok_json:
        return JSONResponse({"message": "Invalid JSON payload."}, status_code=400)
    try:
        target_id = int(body.get("admin_id", 0))
    except (TypeError, ValueError):
        target_id = 0
    ok, status_code, payload = update_admin_approval_status(
        super_admin=admin_user,
        target_admin_id=target_id,
        new_status=str(body.get("decision", "")),
    )
    return JSONResponse(payload, status_code=status_code)


async def admin_logout_endpoint(request: Request) -> JSONResponse:
    """Revoke active Admin JWT session."""
    token = _extract_bearer(request)
    revoked = revoke_admin_jwt(token)
    return JSONResponse({"message": "Logged out cleanly.", "revoked": revoked}, status_code=200)


async def admin_me_endpoint(request: Request) -> JSONResponse:
    """Protected route returning active verified Admin profile."""
    admin_user, err_resp = _require_admin_jwt(request)
    if err_resp is not None:
        return err_resp
    return JSONResponse({"admin": admin_user}, status_code=200)


async def admin_overview_endpoint(request: Request) -> JSONResponse:
    """Protected Admin Overview metrics endpoint."""
    admin_user, err_resp = _require_admin_jwt(request)
    if err_resp is not None:
        return err_resp
    return JSONResponse({"admin": admin_user["username"], "metrics": get_admin_overview_metrics()}, status_code=200)


async def admin_pharmacies_endpoint(request: Request) -> JSONResponse:
    """Protected Pharmacy Management list endpoint."""
    _, err_resp = _require_admin_jwt(request)
    if err_resp is not None:
        return err_resp
    rows = fetch_all(
        """
        SELECT p.pharmacy_id, p.name, p.address, p.city, p.contact_number, p.status, p.is_demo_data, p.updated_at
        FROM Pharmacies p
        ORDER BY p.pharmacy_id ASC
        """
    )
    return JSONResponse({"pharmacies": rows}, status_code=200)


async def admin_activity_logs_endpoint(request: Request) -> JSONResponse:
    """Protected sanitized Activity Logs endpoint."""
    _, err_resp = _require_admin_jwt(request)
    if err_resp is not None:
        return err_resp
    rows = fetch_all(
        "SELECT log_id, actor_role, actor_name, activity_type, description, created_at FROM Activity_Logs ORDER BY log_id DESC LIMIT 50"
    )
    return JSONResponse({"logs": rows}, status_code=200)


def create_app() -> Starlette:
    """Build Starlette Backend REST API app with DB validation, CORS, HTTPS & JWT protection."""
    load_dotenv_file()
    init_err: Optional[str] = None
    try:
        init_db()
        seed_demo_data()
    except DatabaseConnectionError as exc:
        init_err = str(exc)

    routes = [
        Route("/api/health", health_endpoint, methods=["GET"]),
        Route("/api/admin/setup", admin_setup_endpoint, methods=["POST"]),
        Route("/api/admin/register/send-email-otp", reg_send_email_otp, methods=["POST"]),
        Route("/api/admin/register/verify-email-otp", reg_verify_email_otp, methods=["POST"]),
        Route("/api/admin/register/send-phone-otp", reg_send_phone_otp, methods=["POST"]),
        Route("/api/admin/register/verify-phone-otp", reg_verify_phone_otp, methods=["POST"]),
        Route("/api/admin/register", admin_register_endpoint, methods=["POST"]),
        Route("/api/admin/register/direct", admin_register_direct_endpoint, methods=["POST"]),
        Route("/api/admin/login/direct", admin_login_direct_endpoint, methods=["POST"]),
        Route("/api/admin/forgot-password/direct", forgot_password_direct_endpoint, methods=["POST"]),
        Route("/api/admin/login/send-otp", login_send_otp_by_email_endpoint, methods=["POST"]),
        Route("/api/admin/login/complete", login_complete_by_email_endpoint, methods=["POST"]),
        Route("/api/admin/otp/generate", otp_generate_endpoint, methods=["POST"]),
        Route("/api/admin/otp/sms", sms_otp_endpoint, methods=["POST"]),
        Route("/api/admin/otp/email", email_otp_endpoint, methods=["POST"]),
        Route("/api/admin/otp/verify", otp_verify_endpoint, methods=["POST"]),
        Route("/api/admin/login", admin_login_endpoint, methods=["POST"]),
        Route("/api/admin/forgot-password/request", forgot_password_request_endpoint, methods=["POST"]),
        Route("/api/admin/forgot-password/reset", forgot_password_reset_endpoint, methods=["POST"]),
        Route("/api/admin/invitations", admin_create_invitation_endpoint, methods=["POST"]),
        Route("/api/admin/pending-approvals", admin_pending_approvals_endpoint, methods=["GET"]),
        Route("/api/admin/pending-approvals/decide", admin_decide_approval_endpoint, methods=["POST"]),
        Route("/api/admin/logout", admin_logout_endpoint, methods=["POST"]),
        Route("/api/admin/me", admin_me_endpoint, methods=["GET"]),
        Route("/api/admin/overview", admin_overview_endpoint, methods=["GET"]),
        Route("/api/admin/pharmacies", admin_pharmacies_endpoint, methods=["GET"]),
        Route("/api/admin/activity-logs", admin_activity_logs_endpoint, methods=["GET"]),
    ]
    from backend.marketplace_routes import MARKETPLACE_API_ROUTES
    from backend.pharmacy_routes import PHARMACY_API_ROUTES

    routes.extend(PHARMACY_API_ROUTES)
    routes.extend(MARKETPLACE_API_ROUTES)

    asgi_app = Starlette(routes=routes)
    asgi_app.state.db_init_error = init_err
    asgi_app.add_middleware(SecurityHeadersAndHttpsMiddleware)
    asgi_app.add_middleware(
        CORSMiddleware,
        allow_origins=get_cors_origins(),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Admin-Setup-Key"],
    )
    return asgi_app


app = create_app()


async def _invoke_asgi(
    asgi_app: Starlette,
    method: str,
    path: str,
    payload: Optional[dict[str, Any]] = None,
    headers: Optional[dict[str, str]] = None,
) -> tuple[int, dict[str, str], dict[str, Any]]:
    """Invoke the Starlette ASGI app directly in-process without needing external httpx."""
    body_bytes = json.dumps(payload).encode("utf-8") if payload is not None else b""
    req_headers: list[tuple[bytes, bytes]] = [
        (b"host", b"127.0.0.1:8000"),
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body_bytes)).encode("ascii")),
    ]
    for k, v in (headers or {}).items():
        req_headers.append((k.lower().encode("latin-1"), str(v).encode("latin-1")))

    clean_path, _, query_str = path.partition("?")
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": clean_path,
        "raw_path": clean_path.encode("ascii"),
        "query_string": query_str.encode("ascii"),
        "headers": req_headers,
        "client": ("127.0.0.1", 0),
        "server": ("127.0.0.1", 8000),
    }

    sent_body = False
    status_out = 500
    resp_headers: dict[str, str] = {}
    chunks: list[bytes] = []

    async def receive() -> dict[str, Any]:
        nonlocal sent_body
        if not sent_body:
            sent_body = True
            return {"type": "http.request", "body": body_bytes, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        nonlocal status_out, resp_headers
        if message["type"] == "http.response.start":
            status_out = int(message["status"])
            resp_headers = {
                k.decode("latin-1").lower(): v.decode("latin-1")
                for k, v in message.get("headers", [])
            }
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))

    await asgi_app(scope, receive, send)
    raw_resp = b"".join(chunks).decode("utf-8") if chunks else "{}"
    try:
        parsed = json.loads(raw_resp)
    except Exception:
        parsed = {"raw": raw_resp}
    return status_out, resp_headers, parsed


def call_admin_api_inprocess(
    method: str,
    path: str,
    payload: Optional[dict[str, Any]] = None,
    headers: Optional[dict[str, str]] = None,
    asgi_app: Optional[Starlette] = None,
) -> tuple[int, dict[str, str], dict[str, Any]]:
    """Synchronously invoke the Admin API ASGI app in-process (for tests and local embedded fallback)."""
    target_app = asgi_app or app
    return asyncio.run(_invoke_asgi(target_app, method, path, payload=payload, headers=headers))
