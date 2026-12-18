"""Unified REST CRUD APIs for DB health, Users Auth, Medicines, Pharmacies, Reservations & AI Predictions."""

import base64
import hashlib
import hmac
import json
import time
from typing import Any, Optional

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from aiml.smart_search import search_medicines
from aiml.stock_prediction import get_stored_stock_predictions, predict_pharmacy_stockouts
from authentication.admin_auth import verify_admin_jwt
from authentication.auth import login_user, register_user
from customer.reservations import cancel_customer_reservation, create_reservation, get_customer_reservations
from database.db import fetch_all, fetch_one, validate_db_connection
from pharmacy.profile import get_owner_pharmacies, register_or_update_pharmacy
from utils.config import get_env_int, get_jwt_secret, is_google_maps_configured
from utils.maps import (
    DEFAULT_LOCATION,
    clear_user_location_consent,
    combine_nearby_pharmacies,
    compute_distance_km,
    discover_real_pharmacies_within_radius,
    fetch_route_directions,
    geocode_area_city_or_pin,
    get_user_location_consent,
    save_user_location_consent,
    search_nearby_pharmacies_db,
)
from utils.validators import validate_coordinates


def _b64u_enc(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64u_dec(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def create_user_jwt(user: dict[str, Any], now_epoch: Optional[int] = None) -> str:
    """Issue signed HS256 JWT token for an authenticated Customer or Pharmacy Owner."""
    now_ep = int(now_epoch if now_epoch is not None else time.time())
    exp_ep = now_ep + get_env_int("ADMIN_JWT_TTL_SECONDS", 7200)
    header = _b64u_enc(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    payload = _b64u_enc(
        json.dumps(
            {
                "sub": str(user["user_id"]),
                "role": str(user.get("role", "")),
                "mobile": str(user.get("mobile", "")),
                "iat": now_ep,
                "exp": exp_ep,
            },
            separators=(",", ":"),
        ).encode("utf-8")
    )
    sig = hmac.new(get_jwt_secret().encode("utf-8"), f"{header}.{payload}".encode("ascii"), hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64u_enc(sig)}"


def verify_user_jwt(token: str, expected_roles: tuple[str, ...] = ("customer", "pharmacy_owner")) -> tuple[bool, str, Optional[dict[str, Any]]]:
    """Verify HS256 JWT token and load active user from database."""
    if not token or token.count(".") != 2:
        return False, "Missing or malformed authentication token.", None
    try:
        h, p, s = token.split(".", 2)
        expected = hmac.new(get_jwt_secret().encode("utf-8"), f"{h}.{p}".encode("ascii"), hashlib.sha256).digest()
        if not hmac.compare_digest(_b64u_dec(s), expected):
            return False, "Invalid JWT signature.", None
        payload = json.loads(_b64u_dec(p).decode("utf-8"))
    except Exception:
        return False, "Malformed token.", None

    role = payload.get("role", "")
    if role not in expected_roles:
        return False, f"Forbidden: requires role in {', '.join(expected_roles)}.", None
    if int(payload.get("exp", 0)) <= int(time.time()):
        return False, "Session expired. Please sign in again.", None

    user_row = fetch_one(
        "SELECT user_id, full_name, mobile, role, is_active FROM Users WHERE user_id = ? AND role = ?",
        (int(payload.get("sub", 0)), role),
    )
    if user_row is None or not user_row["is_active"]:
        return False, "User account is inactive or missing.", None
    return True, "Authenticated.", user_row


async def _parse_json(request: Request) -> tuple[bool, dict[str, Any]]:
    try:
        raw = await request.body()
        data = json.loads(raw.decode("utf-8")) if raw else {}
        return (True, data) if isinstance(data, dict) else (False, {})
    except Exception:
        return False, {}


def _bearer(request: Request) -> str:
    auth = request.headers.get("authorization", "").strip()
    return auth[7:].strip() if auth.lower().startswith("bearer ") else ""


def _require_customer(request: Request) -> tuple[Optional[dict[str, Any]], Optional[JSONResponse]]:
    ok, msg, user = verify_user_jwt(_bearer(request), expected_roles=("customer",))
    if not ok or user is None:
        return None, JSONResponse({"message": msg}, status_code=403 if "Forbidden" in msg else 401)
    return user, None


def _require_signed_in_user(request: Request) -> tuple[Optional[dict[str, Any]], Optional[JSONResponse]]:
    ok, msg, user = verify_user_jwt(_bearer(request), expected_roles=("customer", "pharmacy_owner"))
    if not ok or user is None:
        return None, JSONResponse({"message": msg}, status_code=403 if "Forbidden" in msg else 401)
    return user, None


def _require_owner_or_admin(request: Request) -> tuple[Optional[dict[str, Any]], Optional[JSONResponse]]:
    tok = _bearer(request)
    if not tok:
        return None, JSONResponse({"message": "Missing authentication token."}, status_code=401)
    ok_adm, _, adm = verify_admin_jwt(tok)
    if ok_adm and adm is not None:
        return {"role": "admin", "admin_id": adm["admin_id"], "full_name": adm["full_name"]}, None
    ok_own, msg, own = verify_user_jwt(tok, expected_roles=("pharmacy_owner",))
    if ok_own and own is not None:
        return own, None
    return None, JSONResponse({"message": msg}, status_code=403 if "Forbidden" in msg else 401)


async def db_health_endpoint(request: Request) -> JSONResponse:
    """Validate centralized MySQL/SQLite connectivity without leaking secrets."""
    info = validate_db_connection()
    if info.get("connected"):
        return JSONResponse({"status": "ok", **info}, status_code=200)
    return JSONResponse({"status": "error", **info}, status_code=503)


async def auth_register_endpoint(request: Request) -> JSONResponse:
    """Register a customer or pharmacy owner in the primary database."""
    ok_j, body = await _parse_json(request)
    if not ok_j:
        return JSONResponse({"message": "Invalid JSON payload."}, status_code=400)

    ok, msg, user = register_user(
        full_name=str(body.get("full_name", "")),
        mobile=str(body.get("mobile", "")),
        password=str(body.get("password", "")),
        confirm_password=str(body.get("confirm_password", "")),
        role=str(body.get("role", "customer")),
        otp_verified=bool(body.get("otp_verified", False)),
    )
    if not ok or user is None:
        return JSONResponse({"message": msg}, status_code=400)
    return JSONResponse({"message": msg, "user": user, "token": create_user_jwt(user)}, status_code=201)


async def auth_login_endpoint(request: Request) -> JSONResponse:
    """Authenticate a customer or pharmacy owner and issue a signed JWT."""
    ok_j, body = await _parse_json(request)
    if not ok_j:
        return JSONResponse({"message": "Invalid JSON payload."}, status_code=400)

    expected_role = str(body.get("role", "customer"))
    ok, msg, user = login_user(
        mobile=str(body.get("mobile", "")),
        password=str(body.get("password", "")),
        expected_role=expected_role,
    )
    if not ok or user is None:
        return JSONResponse({"message": msg}, status_code=401)
    return JSONResponse({"message": msg, "user": user, "token": create_user_jwt(user)}, status_code=200)


async def medicines_list_endpoint(request: Request) -> JSONResponse:
    """Search or list medicines with approved pharmacy stock & prices."""
    query = str(request.query_params.get("q", "")).strip()
    try:
        lat = float(request.query_params.get("lat", DEFAULT_LOCATION[0]))
        lon = float(request.query_params.get("lon", DEFAULT_LOCATION[1]))
    except (TypeError, ValueError):
        return JSONResponse({"message": "Invalid latitude or longitude."}, status_code=400)

    if query:
        res = search_medicines(query, user_lat=lat, user_lon=lon)
        return JSONResponse(res, status_code=200)

    rows = fetch_all(
        """
        SELECT
            i.inventory_id,
            i.pharmacy_id,
            i.medicine_id,
            i.quantity,
            i.price,
            i.expiry_date,
            i.updated_at,
            m.name AS medicine_name,
            m.kannada_name,
            m.strength,
            m.dosage_form,
            m.manufacturer,
            m.category,
            p.name AS pharmacy_name,
            p.address AS pharmacy_address,
            p.latitude,
            p.longitude
        FROM Inventory i
        INNER JOIN Medicines m ON m.medicine_id = i.medicine_id
        INNER JOIN Pharmacies p ON p.pharmacy_id = i.pharmacy_id
        INNER JOIN Users u ON u.user_id = p.owner_id
        WHERE p.status = 'Approved' AND u.is_active = 1 AND i.quantity > 0
        ORDER BY m.name ASC, m.strength ASC, i.price ASC
        """
    )
    return JSONResponse({"medicines": rows}, status_code=200)


async def pharmacies_list_endpoint(request: Request) -> JSONResponse:
    """List approved active pharmacies with recorded stock counts and distance."""
    try:
        lat = float(request.query_params.get("lat", DEFAULT_LOCATION[0]))
        lon = float(request.query_params.get("lon", DEFAULT_LOCATION[1]))
        radius_raw = request.query_params.get("radius_km")
        radius_km = float(radius_raw) if radius_raw is not None else None
    except (TypeError, ValueError):
        return JSONResponse({"message": "Invalid coordinate or radius parameters."}, status_code=400)

    ok_c, coord_msg = validate_coordinates(lat, lon)
    if not ok_c:
        return JSONResponse({"message": coord_msg}, status_code=400)

    pharmacies = search_nearby_pharmacies_db(
        user_lat=lat,
        user_lon=lon,
        radius_km=radius_km,
        area_or_pin=str(request.query_params.get("area_or_pin", "")),
        medicine_q=str(request.query_params.get("medicine_q", "")),
        only_with_stock=str(request.query_params.get("only_with_stock", "1")) != "0",
        sort_by=str(request.query_params.get("sort_by", "nearest")),
    )
    return JSONResponse({"pharmacies": pharmacies}, status_code=200)


async def location_config_endpoint(request: Request) -> JSONResponse:
    """Return non-secret location & Google Maps provider status."""
    gm_enabled = is_google_maps_configured()
    return JSONResponse(
        {
            "google_maps_configured": gm_enabled,
            "map_provider": "google_maps" if gm_enabled else "openstreetmap_fallback",
            "required_env_var": "GOOGLE_MAPS_API_KEY",
            "default_radius_km": get_env_int("LOCATION_DEFAULT_RADIUS_KM", 5),
        },
        status_code=200,
    )


async def location_nearby_endpoint(request: Request) -> JSONResponse:
    """Search nearby pharmacies within 5 km default radius (optional live Google Places / OSM Overpass discovery)."""
    try:
        lat = float(request.query_params.get("lat", DEFAULT_LOCATION[0]))
        lon = float(request.query_params.get("lon", DEFAULT_LOCATION[1]))
        radius_raw = request.query_params.get("radius_km")
        if radius_raw is None:
            radius_km: Optional[float] = 5.0
        elif radius_raw in ("", "all"):
            radius_km = None
        else:
            radius_km = float(radius_raw)
    except (TypeError, ValueError):
        return JSONResponse({"message": "Invalid coordinate or radius parameters."}, status_code=400)

    ok_c, coord_msg = validate_coordinates(lat, lon)
    if not ok_c:
        return JSONResponse({"message": coord_msg}, status_code=400)
    if radius_km is not None and radius_km <= 0:
        return JSONResponse({"message": "radius_km must be greater than zero."}, status_code=400)

    area_or_pin = str(request.query_params.get("area_or_pin", "")).strip()
    medicine_q = str(request.query_params.get("medicine_q", "")).strip()
    only_with_stock = str(request.query_params.get("only_with_stock", "1")) != "0"
    sort_by = str(request.query_params.get("sort_by", "nearest")).strip().lower()
    discover_live = str(request.query_params.get("discover", "0")) == "1"

    db_pharmacies = search_nearby_pharmacies_db(
        user_lat=lat,
        user_lon=lon,
        radius_km=radius_km,
        area_or_pin=area_or_pin,
        medicine_q=medicine_q,
        only_with_stock=only_with_stock,
        sort_by=sort_by,
    )

    discovery_source = "Database Registry Only"
    discovery_warning = ""
    pharmacies = db_pharmacies
    if discover_live and not medicine_q:
        disc = discover_real_pharmacies_within_radius(
            user_lat=lat,
            user_lon=lon,
            radius_km=radius_km or 5.0,
            area_or_pin=area_or_pin,
        )
        discovery_source = str(disc.get("source") or "")
        discovery_warning = str(disc.get("warning") or "")
        pharmacies = combine_nearby_pharmacies(
            db_pharmacies=db_pharmacies,
            discovered_pharmacies=disc.get("pharmacies", []),
            radius_km=radius_km,
            sort_by=sort_by,
        )

    return JSONResponse(
        {
            "origin": {"latitude": round(lat, 6), "longitude": round(lon, 6)},
            "radius_km": radius_km,
            "count": len(pharmacies),
            "discovery_source": discovery_source,
            "discovery_warning": discovery_warning,
            "pharmacies": pharmacies,
        },
        status_code=200,
    )


async def location_geocode_endpoint(request: Request) -> JSONResponse:
    """Resolve an area name, city, or 6-digit PIN code to real geographic coordinates."""
    ok_j, body = await _parse_json(request)
    if not ok_j:
        return JSONResponse({"message": "Invalid JSON payload."}, status_code=400)
    query = str(body.get("query", "")).strip()
    ok, msg, loc = geocode_area_city_or_pin(query)
    if not ok or loc is None:
        return JSONResponse({"message": msg}, status_code=404 if len(query) >= 2 else 400)
    return JSONResponse({"message": msg, "location": loc}, status_code=200)


async def location_directions_endpoint(request: Request) -> JSONResponse:
    """Calculate route preview geometry, road/geodesic distance, and Google Maps navigation URL."""
    ok_j, body = await _parse_json(request)
    if not ok_j:
        return JSONResponse({"message": "Invalid JSON payload."}, status_code=400)
    try:
        o_lat = float(body.get("origin_lat"))
        o_lon = float(body.get("origin_lon"))
        d_lat = float(body.get("dest_lat"))
        d_lon = float(body.get("dest_lon"))
    except (TypeError, ValueError):
        return JSONResponse({"message": "Valid origin_lat, origin_lon, dest_lat, and dest_lon are required."}, status_code=400)

    ok_o, msg_o = validate_coordinates(o_lat, o_lon)
    if not ok_o:
        return JSONResponse({"message": f"Origin: {msg_o}"}, status_code=400)
    ok_d, msg_d = validate_coordinates(d_lat, d_lon)
    if not ok_d:
        return JSONResponse({"message": f"Destination: {msg_d}"}, status_code=400)

    route = fetch_route_directions(
        origin_lat=o_lat,
        origin_lon=o_lon,
        dest_lat=d_lat,
        dest_lon=d_lon,
        travel_mode=str(body.get("travel_mode", "driving")),
    )
    return JSONResponse(route, status_code=200)


async def location_consent_session_endpoint(request: Request) -> JSONResponse:
    """Read, consent-store, or clear user's GPS coordinates — never persists without explicit permission."""
    user, err = _require_signed_in_user(request)
    if err:
        return err

    uid = int(user["user_id"])
    if request.method == "GET":
        saved = get_user_location_consent(uid)
        return JSONResponse({"saved": bool(saved), "location": saved}, status_code=200)

    if request.method == "DELETE":
        clear_user_location_consent(uid)
        return JSONResponse({"cleared": True, "message": "Saved GPS location removed."}, status_code=200)

    ok_j, body = await _parse_json(request)
    if not ok_j:
        return JSONResponse({"message": "Invalid JSON payload."}, status_code=400)

    permission_granted = bool(body.get("permission_granted", False))
    try:
        lat = float(body.get("latitude")) if body.get("latitude") is not None else None
        lon = float(body.get("longitude")) if body.get("longitude") is not None else None
        acc = float(body.get("accuracy_meters", 0.0) or 0.0)
    except (TypeError, ValueError):
        return JSONResponse({"message": "Invalid GPS coordinates or accuracy value."}, status_code=400)

    if not permission_granted:
        clear_user_location_consent(uid)
        return JSONResponse(
            {
                "stored": False,
                "message": "Location permission denied or not granted — precise coordinates were not stored.",
            },
            status_code=403,
        )

    ok_s, msg_s = save_user_location_consent(
        user_id=uid,
        permission_granted=True,
        latitude=lat,
        longitude=lon,
        accuracy_meters=acc,
        source=str(body.get("source", "gps")),
        area_label=str(body.get("area_label", "")),
    )
    return JSONResponse({"stored": ok_s, "message": msg_s}, status_code=200 if ok_s else 400)


async def reservations_api_endpoint(request: Request) -> JSONResponse:
    """Customer reservation CRUD endpoints backed by atomic database transactions."""
    user, err = _require_customer(request)
    if err:
        return err

    if request.method == "GET":
        rows = get_customer_reservations(int(user["user_id"]))
        return JSONResponse({"reservations": rows}, status_code=200)

    ok_j, body = await _parse_json(request)
    if not ok_j:
        return JSONResponse({"message": "Invalid JSON payload."}, status_code=400)

    if request.method == "POST":
        ok, msg, res_id = create_reservation(
            customer_id=int(user["user_id"]),
            pharmacy_id=int(body.get("pharmacy_id", 0)),
            inventory_id=int(body.get("inventory_id", 0)),
            quantity=int(body.get("quantity", 0)),
            prepayment_mode=str(body.get("prepayment_mode", "Pay at Pharmacy")),
            pickup_time=str(body.get("pickup_time", "")),
            notes=str(body.get("notes", "")),
        )
        return JSONResponse({"message": msg, "reservation_id": res_id}, status_code=201 if ok else 400)

    res_id_val = request.query_params.get("reservation_id") or body.get("reservation_id") or 0
    ok, msg = cancel_customer_reservation(int(user["user_id"]), int(res_id_val))
    return JSONResponse({"message": msg}, status_code=200 if ok else 400)


async def predictions_api_endpoint(request: Request) -> JSONResponse:
    """Read or compute-and-store AI Stock Prediction rows in AI_Stock_Predictions."""
    actor, err = _require_owner_or_admin(request)
    if err:
        return err

    raw_pid = request.query_params.get("pharmacy_id")
    if raw_pid is None and request.method == "POST":
        _, body = await _parse_json(request)
        raw_pid = body.get("pharmacy_id")
    else:
        body = {}

    if actor.get("role") == "pharmacy_owner":
        owned = get_owner_pharmacies(int(actor["user_id"]))
        if not owned:
            return JSONResponse({"message": "No pharmacy found for owner."}, status_code=404)
        pid = int(raw_pid) if raw_pid else int(owned[0]["pharmacy_id"])
        if pid not in {int(p["pharmacy_id"]) for p in owned}:
            return JSONResponse({"message": "Unauthorized pharmacy access."}, status_code=403)
    else:
        if raw_pid is None:
            return JSONResponse({"message": "pharmacy_id is required."}, status_code=400)
        pid = int(raw_pid)

    if request.method == "POST" or request.query_params.get("refresh") == "1":
        horizon = int(request.query_params.get("horizon_days") or body.get("horizon_days") or 14)
        preds = predict_pharmacy_stockouts(pid, horizon_days=horizon)
        return JSONResponse({"pharmacy_id": pid, "predictions": preds}, status_code=200)

    stored = get_stored_stock_predictions(pid)
    if not stored:
        preds = predict_pharmacy_stockouts(pid, horizon_days=14)
        stored = get_stored_stock_predictions(pid) or preds
    return JSONResponse({"pharmacy_id": pid, "predictions": stored}, status_code=200)


async def pharmacy_profile_api_endpoint(request: Request) -> JSONResponse:
    """Get owned pharmacies or register/update a pharmacy profile."""
    ok, msg, owner = verify_user_jwt(_bearer(request), expected_roles=("pharmacy_owner",))
    if not ok or owner is None:
        return JSONResponse({"message": msg}, status_code=403 if "Forbidden" in msg else 401)

    if request.method == "GET":
        return JSONResponse({"pharmacies": get_owner_pharmacies(int(owner["user_id"]))}, status_code=200)

    ok_j, body = await _parse_json(request)
    if not ok_j:
        return JSONResponse({"message": "Invalid JSON payload."}, status_code=400)
    raw_pid = body.get("pharmacy_id")
    ok_s, msg_s, pid = register_or_update_pharmacy(
        owner_id=int(owner["user_id"]),
        owner_name=owner["full_name"],
        name=str(body.get("name", "")),
        address=str(body.get("address", "")),
        city=str(body.get("city", "Bengaluru")),
        contact_number=str(body.get("contact_number", "")),
        latitude=float(body.get("latitude", DEFAULT_LOCATION[0])),
        longitude=float(body.get("longitude", DEFAULT_LOCATION[1])),
        pharmacy_id=int(raw_pid) if raw_pid else None,
    )
    return JSONResponse({"message": msg_s, "pharmacy_id": pid}, status_code=(201 if raw_pid is None else 200) if ok_s else 400)


MARKETPLACE_API_ROUTES = [
    Route("/api/db/health", db_health_endpoint, methods=["GET"]),
    Route("/api/auth/register", auth_register_endpoint, methods=["POST"]),
    Route("/api/auth/login", auth_login_endpoint, methods=["POST"]),
    Route("/api/medicines", medicines_list_endpoint, methods=["GET"]),
    Route("/api/pharmacies", pharmacies_list_endpoint, methods=["GET"]),
    Route("/api/location/config", location_config_endpoint, methods=["GET"]),
    Route("/api/location/nearby", location_nearby_endpoint, methods=["GET"]),
    Route("/api/location/geocode", location_geocode_endpoint, methods=["POST"]),
    Route("/api/location/directions", location_directions_endpoint, methods=["POST"]),
    Route("/api/location/consent-session", location_consent_session_endpoint, methods=["GET", "POST", "DELETE"]),
    Route("/api/reservations", reservations_api_endpoint, methods=["GET", "POST", "DELETE"]),
    Route("/api/predictions", predictions_api_endpoint, methods=["GET", "POST"]),
    Route("/api/pharmacy/profile", pharmacy_profile_api_endpoint, methods=["GET", "POST"]),
]
