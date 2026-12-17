"""Role-based JWT Pharmacy Owner REST API routes mounted on backend/admin_api.py."""

import base64
import hashlib
import hmac
import json
from typing import Any, Optional

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from aiml.stock_prediction import predict_pharmacy_stockouts
from authentication.auth import login_user
from database.db import fetch_one
from pharmacy.dashboard import get_pharmacy_dashboard_metrics
from pharmacy.inventory import (
    add_or_update_inventory_item,
    create_supplier,
    delete_inventory_row,
    get_pharmacy_inventory,
    get_pharmacy_purchase_orders,
    get_pharmacy_stock_history,
    get_pharmacy_suppliers,
    record_purchase_restock,
    update_inventory_row,
)
from pharmacy.profile import get_owner_pharmacies
from pharmacy.reservations import expire_stale_reservations, get_owner_reservations, update_owner_reservation_status
from pharmacy.sales import get_pharmacy_sales, record_multi_item_sale, record_sale
from utils.config import get_env_int, get_jwt_secret


def _b64u_enc(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64u_dec(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def create_owner_jwt(owner_user: dict[str, Any], now_epoch: Optional[int] = None) -> str:
    """Issue signed HS256 JWT token for an authenticated active Pharmacy Owner."""
    import time

    now_ep = int(now_epoch if now_epoch is not None else time.time())
    exp_ep = now_ep + get_env_int("ADMIN_JWT_TTL_SECONDS", 7200)
    header = _b64u_enc(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    payload = _b64u_enc(
        json.dumps(
            {
                "sub": str(owner_user["user_id"]),
                "role": "pharmacy_owner",
                "mobile": owner_user.get("mobile", ""),
                "iat": now_ep,
                "exp": exp_ep,
            },
            separators=(",", ":"),
        ).encode("utf-8")
    )
    sig = hmac.new(get_jwt_secret().encode("utf-8"), f"{header}.{payload}".encode("ascii"), hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64u_enc(sig)}"


def verify_owner_jwt(token: str) -> tuple[bool, str, Optional[dict[str, Any]]]:
    """Verify HS256 JWT signature, expiry & active pharmacy_owner role."""
    import time

    if not token or token.count(".") != 2:
        return False, "Missing or malformed owner authentication token.", None
    try:
        h, p, s = token.split(".", 2)
        expected = hmac.new(get_jwt_secret().encode("utf-8"), f"{h}.{p}".encode("ascii"), hashlib.sha256).digest()
        if not hmac.compare_digest(_b64u_dec(s), expected):
            return False, "Invalid JWT signature.", None
        payload = json.loads(_b64u_dec(p).decode("utf-8"))
    except Exception:
        return False, "Malformed token.", None

    if payload.get("role") != "pharmacy_owner":
        return False, "Forbidden: pharmacy_owner role required.", None
    if int(payload.get("exp", 0)) <= int(time.time()):
        return False, "Owner session expired.", None

    owner_row = fetch_one(
        "SELECT user_id, full_name, mobile, role, is_active FROM Users WHERE user_id = ? AND role = 'pharmacy_owner'",
        (int(payload.get("sub", 0)),),
    )
    if owner_row is None or not owner_row["is_active"]:
        return False, "Pharmacy owner account is inactive.", None
    return True, "Authenticated.", owner_row


def _require_owner(request: Request) -> tuple[Optional[dict[str, Any]], Optional[JSONResponse]]:
    auth = request.headers.get("authorization", "").strip()
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    ok, msg, user = verify_owner_jwt(token)
    if not ok or user is None:
        return None, JSONResponse({"message": msg}, status_code=403 if "Forbidden" in msg else 401)
    return user, None


def _resolve_owned_pharmacy(request: Request, owner_id: int, body: Optional[dict[str, Any]] = None) -> tuple[Optional[int], Optional[JSONResponse]]:
    raw_pid = request.query_params.get("pharmacy_id") or (body.get("pharmacy_id") if body else None)
    if raw_pid is not None:
        try:
            pid = int(raw_pid)
        except (TypeError, ValueError):
            return None, JSONResponse({"message": "Invalid pharmacy_id."}, status_code=400)
        row = fetch_one("SELECT pharmacy_id FROM Pharmacies WHERE pharmacy_id = ? AND owner_id = ?", (pid, owner_id))
        if row is None:
            return None, JSONResponse({"message": "Unauthorized or pharmacy not found."}, status_code=403)
        return pid, None

    phs = get_owner_pharmacies(owner_id)
    if not phs:
        return None, JSONResponse({"message": "No pharmacy registered for this owner."}, status_code=404)
    return int(phs[0]["pharmacy_id"]), None


async def _parse_json(request: Request) -> tuple[bool, dict[str, Any]]:
    try:
        raw = await request.body()
        data = json.loads(raw.decode("utf-8")) if raw else {}
        return (True, data) if isinstance(data, dict) else (False, {})
    except Exception:
        return False, {}


async def pharmacy_login_api(request: Request) -> JSONResponse:
    """Authenticate Pharmacy Owner and issue signed JWT token."""
    ok_j, body = await _parse_json(request)
    if not ok_j:
        return JSONResponse({"message": "Invalid JSON body."}, status_code=400)
    ok, msg, user = login_user(str(body.get("mobile", "")), str(body.get("password", "")), expected_role="pharmacy_owner")
    if not ok or user is None:
        return JSONResponse({"message": msg}, status_code=401)
    return JSONResponse({"message": msg, "token": create_owner_jwt(user), "owner": user}, status_code=200)


async def pharmacy_dashboard_api(request: Request) -> JSONResponse:
    owner, err = _require_owner(request)
    if err:
        return err
    pid, perr = _resolve_owned_pharmacy(request, int(owner["user_id"]))
    if perr:
        return perr
    return JSONResponse({"pharmacy_id": pid, "metrics": get_pharmacy_dashboard_metrics(pid)}, status_code=200)


async def pharmacy_inventory_api(request: Request) -> JSONResponse:
    owner, err = _require_owner(request)
    if err:
        return err
    pid, perr = _resolve_owned_pharmacy(request, int(owner["user_id"]))
    if perr:
        return perr
    return JSONResponse({"pharmacy_id": pid, "inventory": get_pharmacy_inventory(pid)}, status_code=200)


async def pharmacy_medicines_api(request: Request) -> JSONResponse:
    owner, err = _require_owner(request)
    if err:
        return err
    ok_j, body = await _parse_json(request)
    if not ok_j:
        return JSONResponse({"message": "Invalid JSON body."}, status_code=400)
    pid, perr = _resolve_owned_pharmacy(request, int(owner["user_id"]), body)
    if perr:
        return perr

    if request.method == "POST":
        ok, msg, inv_id = add_or_update_inventory_item(
            owner_id=int(owner["user_id"]),
            owner_name=owner["full_name"],
            pharmacy_id=int(pid),
            medicine_name=str(body.get("medicine_name", "")),
            strength=str(body.get("strength", "")),
            dosage_form=str(body.get("dosage_form", "Tablet")),
            manufacturer=str(body.get("manufacturer", "")),
            batch_number=str(body.get("batch_number", "BATCH-01")),
            expiry_date=str(body.get("expiry_date", "")),
            quantity=int(body.get("quantity", 0)),
            price=float(body.get("price", 0.0)),
            min_stock_level=int(body.get("min_stock_level", 10)),
            category=str(body.get("category", "General")),
            purchase_price=float(body.get("purchase_price", 0.0)),
            description=str(body.get("description", "")),
        )
        return JSONResponse({"message": msg, "inventory_id": inv_id}, status_code=201 if ok else 400)

    if request.method == "PUT":
        ok, msg = update_inventory_row(
            owner_id=int(owner["user_id"]),
            owner_name=owner["full_name"],
            inventory_id=int(body.get("inventory_id", 0)),
            quantity=int(body.get("quantity", 0)),
            price=float(body.get("price", 0.0)),
            min_stock_level=int(body.get("min_stock_level", 10)),
            expiry_date=str(body.get("expiry_date", "")),
            purchase_price=float(body["purchase_price"]) if "purchase_price" in body else None,
            category=body.get("category"),
            manufacturer=body.get("manufacturer"),
            description=body.get("description"),
            batch_number=body.get("batch_number"),
        )
        return JSONResponse({"message": msg}, status_code=200 if ok else 400)

    ok, msg = delete_inventory_row(int(owner["user_id"]), owner["full_name"], int(body.get("inventory_id", 0)))
    return JSONResponse({"message": msg}, status_code=200 if ok else 400)


async def pharmacy_suppliers_api(request: Request) -> JSONResponse:
    owner, err = _require_owner(request)
    if err:
        return err
    if request.method == "GET":
        pid, perr = _resolve_owned_pharmacy(request, int(owner["user_id"]))
        if perr:
            return perr
        return JSONResponse({"suppliers": get_pharmacy_suppliers(pid)}, status_code=200)

    ok_j, body = await _parse_json(request)
    if not ok_j:
        return JSONResponse({"message": "Invalid JSON."}, status_code=400)
    pid, perr = _resolve_owned_pharmacy(request, int(owner["user_id"]), body)
    if perr:
        return perr
    ok, msg, sid = create_supplier(
        int(owner["user_id"]),
        int(pid),
        str(body.get("name", "")),
        str(body.get("contact_person", "")),
        str(body.get("phone", "")),
        str(body.get("email", "")),
        str(body.get("address", "")),
    )
    return JSONResponse({"message": msg, "supplier_id": sid}, status_code=201 if ok else 400)


async def pharmacy_purchase_orders_api(request: Request) -> JSONResponse:
    owner, err = _require_owner(request)
    if err:
        return err
    if request.method == "GET":
        pid, perr = _resolve_owned_pharmacy(request, int(owner["user_id"]))
        if perr:
            return perr
        return JSONResponse({"purchase_orders": get_pharmacy_purchase_orders(pid)}, status_code=200)

    ok_j, body = await _parse_json(request)
    if not ok_j:
        return JSONResponse({"message": "Invalid JSON."}, status_code=400)
    pid, perr = _resolve_owned_pharmacy(request, int(owner["user_id"]), body)
    if perr:
        return perr
    ok, msg, po_id = record_purchase_restock(
        owner_id=int(owner["user_id"]),
        owner_name=owner["full_name"],
        pharmacy_id=int(pid),
        inventory_id=int(body.get("inventory_id", 0)),
        supplier_id=int(body["supplier_id"]) if body.get("supplier_id") else None,
        added_qty=int(body.get("added_qty", 0)),
        unit_cost=float(body.get("unit_cost", 0.0)),
        new_expiry=body.get("new_expiry"),
        notes=str(body.get("notes", "")),
    )
    return JSONResponse({"message": msg, "po_id": po_id}, status_code=201 if ok else 400)


async def pharmacy_stock_history_api(request: Request) -> JSONResponse:
    owner, err = _require_owner(request)
    if err:
        return err
    pid, perr = _resolve_owned_pharmacy(request, int(owner["user_id"]))
    if perr:
        return perr
    return JSONResponse({"stock_history": get_pharmacy_stock_history(pid)}, status_code=200)


async def pharmacy_sales_api(request: Request) -> JSONResponse:
    owner, err = _require_owner(request)
    if err:
        return err
    if request.method == "GET":
        pid, perr = _resolve_owned_pharmacy(request, int(owner["user_id"]))
        if perr:
            return perr
        return JSONResponse({"sales": get_pharmacy_sales(pid)}, status_code=200)

    ok_j, body = await _parse_json(request)
    if not ok_j:
        return JSONResponse({"message": "Invalid JSON."}, status_code=400)
    pid, perr = _resolve_owned_pharmacy(request, int(owner["user_id"]), body)
    if perr:
        return perr

    if isinstance(body.get("items"), list):
        ok, msg, inv_no = record_multi_item_sale(
            owner_id=int(owner["user_id"]),
            owner_name=owner["full_name"],
            pharmacy_id=int(pid),
            cart_items=body["items"],
            discount_percent=float(body.get("discount_percent", 0.0)),
            authorized_by=str(body.get("authorized_by", "")),
            customer_name=str(body.get("customer_name", "Walk-In Customer")),
            sale_date=body.get("sale_date"),
        )
        return JSONResponse({"message": msg, "invoice_number": inv_no}, status_code=201 if ok else 400)

    ok, msg, sid = record_sale(
        owner_id=int(owner["user_id"]),
        owner_name=owner["full_name"],
        pharmacy_id=int(pid),
        inventory_id=int(body.get("inventory_id", 0)),
        quantity_sold=int(body.get("quantity_sold", 0)),
        sale_date=body.get("sale_date"),
        discount_percent=float(body.get("discount_percent", 0.0)),
        authorized_by=str(body.get("authorized_by", "")),
        customer_name=str(body.get("customer_name", "Walk-In Customer")),
    )
    return JSONResponse({"message": msg, "sale_id": sid}, status_code=201 if ok else 400)


async def pharmacy_reservations_api(request: Request) -> JSONResponse:
    owner, err = _require_owner(request)
    if err:
        return err
    if request.method == "GET":
        pid, perr = _resolve_owned_pharmacy(request, int(owner["user_id"]))
        if perr:
            return perr
        return JSONResponse({"reservations": get_owner_reservations(pid)}, status_code=200)

    ok_j, body = await _parse_json(request)
    if not ok_j:
        return JSONResponse({"message": "Invalid JSON."}, status_code=400)
    if body.get("action") == "expire_stale":
        pid, perr = _resolve_owned_pharmacy(request, int(owner["user_id"]), body)
        if perr:
            return perr
        cnt, msg = expire_stale_reservations(int(owner["user_id"]), owner["full_name"], int(pid), int(body.get("expiry_hours", 24)))
        return JSONResponse({"released_count": cnt, "message": msg}, status_code=200)

    ok, msg = update_owner_reservation_status(
        int(owner["user_id"]),
        owner["full_name"],
        int(body.get("reservation_id", 0)),
        str(body.get("status", "")),
    )
    return JSONResponse({"message": msg}, status_code=200 if ok else 400)


async def pharmacy_predictions_api(request: Request) -> JSONResponse:
    owner, err = _require_owner(request)
    if err:
        return err
    pid, perr = _resolve_owned_pharmacy(request, int(owner["user_id"]))
    if perr:
        return perr
    horizon = int(request.query_params.get("horizon_days", 14))
    return JSONResponse({"predictions": predict_pharmacy_stockouts(pid, horizon_days=horizon)}, status_code=200)


PHARMACY_API_ROUTES = [
    Route("/api/pharmacy/login", pharmacy_login_api, methods=["POST"]),
    Route("/api/pharmacy/dashboard", pharmacy_dashboard_api, methods=["GET"]),
    Route("/api/pharmacy/inventory", pharmacy_inventory_api, methods=["GET"]),
    Route("/api/pharmacy/medicines", pharmacy_medicines_api, methods=["POST", "PUT", "DELETE"]),
    Route("/api/pharmacy/suppliers", pharmacy_suppliers_api, methods=["GET", "POST"]),
    Route("/api/pharmacy/purchase-orders", pharmacy_purchase_orders_api, methods=["GET", "POST"]),
    Route("/api/pharmacy/stock-history", pharmacy_stock_history_api, methods=["GET"]),
    Route("/api/pharmacy/sales", pharmacy_sales_api, methods=["GET", "POST"]),
    Route("/api/pharmacy/reservations", pharmacy_reservations_api, methods=["GET", "POST"]),
    Route("/api/pharmacy/predictions", pharmacy_predictions_api, methods=["GET"]),
]
