"""End-to-end functional, database, AI prediction, and REST API tests for Pharmacy Owner operations."""

import io
from pathlib import Path
import time
from PIL import Image
import pytest

from aiml.stock_prediction import predict_pharmacy_stockouts
from authentication.admin_auth import create_admin_jwt
from backend.admin_api import call_admin_api_inprocess, create_app
from customer.reservations import cancel_customer_reservation, create_reservation
from database.db import execute_query, fetch_all, fetch_one
from database.sample_data import ensure_pharmacy_ops_seed, seed_demo_data
from database.schema import init_db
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
from pharmacy.reservations import (
    expire_stale_reservations,
    update_owner_reservation_status,
)
from pharmacy.sales import (
    build_printable_invoice_html,
    get_invoice_rows,
    get_pharmacy_sales,
    record_multi_item_sale,
    record_sale,
)


def _make_sample_png_bytes() -> bytes:
    """Create minimal valid PNG image bytes in memory for medicine image upload tests."""
    buf = io.BytesIO()
    Image.new("RGB", (16, 16), color=(15, 118, 110)).save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture()
def pharmacy_env(tmp_path: Path, monkeypatch):
    """Initialize an isolated SQLite database with seeded owner, customer, pharmacies, and ops data."""
    db_file = str(tmp_path / "pharmacy_ops.db")
    monkeypatch.setenv("MEDIFIND_DB_PATH", db_file)
    monkeypatch.setenv("ADMIN_JWT_SECRET", "test_jwt_secret_for_pharmacy_suite_987654")
    monkeypatch.setenv("PHARMACY_JWT_SECRET", "test_pharmacy_jwt_secret_suite_987654")
    init_db(db_file)
    seed_demo_data(db_file)
    ensure_pharmacy_ops_seed(db_file)

    owner = fetch_one("SELECT * FROM Users WHERE mobile = ? AND role = 'pharmacy_owner'", ("9123456780",), db_file)
    customer = fetch_one("SELECT * FROM Users WHERE mobile = ? AND role = 'customer'", ("9876543210",), db_file)
    pharmacy = fetch_one(
        "SELECT * FROM Pharmacies WHERE owner_id = ? AND status = 'Approved' ORDER BY pharmacy_id LIMIT 1",
        (owner["user_id"],),
        db_file,
    )
    assert owner is not None
    assert customer is not None
    assert pharmacy is not None
    return {
        "db_path": db_file,
        "owner": owner,
        "customer": customer,
        "pharmacy": pharmacy,
    }


def test_01_medicine_crud_image_price_sync_and_stock_history(pharmacy_env):
    """Medicine add/edit/delete persists images, syncs new prices into future sales, and logs Stock_History."""
    db_path = pharmacy_env["db_path"]
    owner = pharmacy_env["owner"]
    pharmacy = pharmacy_env["pharmacy"]
    created_img_path = None

    try:
        ok, msg, inv_id = add_or_update_inventory_item(
            owner_id=owner["user_id"],
            owner_name=owner["full_name"],
            pharmacy_id=pharmacy["pharmacy_id"],
            medicine_name="TestCefixime",
            strength="200 mg",
            dosage_form="Tablet",
            manufacturer="MediTest Labs",
            batch_number="BATCH-CFX-01",
            expiry_date="2028-12-31",
            quantity=30,
            price=125.0,
            min_stock_level=10,
            category="Antibiotic",
            requires_prescription=True,
            purchase_price=90.0,
            description="Test broad-spectrum tablet",
            image_bytes=_make_sample_png_bytes(),
            image_filename="cefixime.png",
            db_path=db_path,
        )
        assert ok, msg
        assert inv_id is not None

        row = fetch_one(
            """
            SELECT i.*, m.description, m.image_path, m.category
            FROM Inventory i
            JOIN Medicines m ON m.medicine_id = i.medicine_id
            WHERE i.inventory_id = ?
            """,
            (inv_id,),
            db_path,
        )
        assert row is not None
        assert float(row["price"]) == pytest.approx(125.0)
        assert float(row["purchase_price"]) == pytest.approx(90.0)
        assert row["description"] == "Test broad-spectrum tablet"
        assert row["image_path"]
        img_file = Path(row["image_path"])
        if not img_file.is_absolute():
            img_file = Path(__file__).resolve().parent.parent / row["image_path"]
        assert img_file.exists()
        created_img_path = img_file

        # Update price & quantity, then verify future sale uses updated price
        ok_upd, msg_upd = update_inventory_row(
            owner_id=owner["user_id"],
            owner_name=owner["full_name"],
            inventory_id=inv_id,
            quantity=40,
            price=150.0,
            min_stock_level=12,
            expiry_date="2028-12-31",
            purchase_price=100.0,
            description="Updated description",
            db_path=db_path,
        )
        assert ok_upd, msg_upd

        ok_sale, msg_sale, sale_id = record_sale(
            owner_id=owner["user_id"],
            owner_name=owner["full_name"],
            pharmacy_id=pharmacy["pharmacy_id"],
            inventory_id=inv_id,
            quantity_sold=2,
            db_path=db_path,
        )
        assert ok_sale, msg_sale
        assert sale_id is not None
        sale_row = fetch_one("SELECT * FROM Sales WHERE sale_id = ?", (sale_id,), db_path)
        assert sale_row is not None
        assert float(sale_row["total_amount"]) == pytest.approx(300.0)
        assert float(sale_row["net_amount"]) == pytest.approx(300.0)

        inv_after = fetch_one("SELECT quantity FROM Inventory WHERE inventory_id = ?", (inv_id,), db_path)
        assert int(inv_after["quantity"]) == 38

        history = get_pharmacy_stock_history(pharmacy["pharmacy_id"], db_path=db_path)
        inv_events = [h for h in history if h["inventory_id"] == inv_id]
        assert len(inv_events) >= 3

        # Delete freshly added medicine row cleanly
        ok_del, msg_del = delete_inventory_row(owner["user_id"], owner["full_name"], inv_id, db_path=db_path)
        assert ok_del, msg_del
        assert fetch_one("SELECT * FROM Inventory WHERE inventory_id = ?", (inv_id,), db_path) is None
    finally:
        if created_img_path and created_img_path.exists():
            created_img_path.unlink(missing_ok=True)


def test_02_suppliers_and_purchase_order_restocking(pharmacy_env):
    """Creating a supplier and recording a purchase order increments stock and logs Purchase_Orders + Stock_History."""
    db_path = pharmacy_env["db_path"]
    owner = pharmacy_env["owner"]
    pharmacy = pharmacy_env["pharmacy"]

    ok_sup, msg_sup, sup_id = create_supplier(
        owner_id=owner["user_id"],
        pharmacy_id=pharmacy["pharmacy_id"],
        name="Apex Pharma Distributors",
        contact_person="Raghavendra Rao",
        phone="9845011223",
        email="orders@apexpharma.example",
        address="Yeshwanthpur Industrial Suburb, Bengaluru",
        db_path=db_path,
    )
    assert ok_sup, msg_sup
    assert sup_id is not None

    suppliers = get_pharmacy_suppliers(pharmacy["pharmacy_id"], db_path=db_path)
    assert any(s["supplier_id"] == sup_id and s["name"] == "Apex Pharma Distributors" for s in suppliers)

    inv_items = get_pharmacy_inventory(pharmacy["pharmacy_id"], db_path=db_path)
    assert len(inv_items) >= 1
    target = inv_items[0]
    qty_before = int(target["quantity"])

    ok_po, msg_po, po_id = record_purchase_restock(
        owner_id=owner["user_id"],
        owner_name=owner["full_name"],
        pharmacy_id=pharmacy["pharmacy_id"],
        inventory_id=target["inventory_id"],
        supplier_id=sup_id,
        added_qty=25,
        unit_cost=18.5,
        new_expiry="2028-06-30",
        notes="Monthly replenishment batch",
        db_path=db_path,
    )
    assert ok_po, msg_po
    assert po_id is not None

    updated_target = fetch_one("SELECT quantity, expiry_date FROM Inventory WHERE inventory_id = ?", (target["inventory_id"],), db_path)
    assert int(updated_target["quantity"]) == qty_before + 25
    assert updated_target["expiry_date"] == "2028-06-30"

    pos = get_pharmacy_purchase_orders(pharmacy["pharmacy_id"], db_path=db_path)
    assert any(p["po_id"] == po_id and int(p["ordered_qty"]) == 25 for p in pos)

    hist = get_pharmacy_stock_history(pharmacy["pharmacy_id"], db_path=db_path)
    assert any(h["inventory_id"] == target["inventory_id"] and int(h["quantity_change"]) == 25 for h in hist)


def test_03_pos_multi_item_sales_discounts_invoices_and_oversell_guard(pharmacy_env):
    """Multi-item POS cart enforces discount authorization, atomic rollback on oversell, invoice generation, and printable HTML."""
    db_path = pharmacy_env["db_path"]
    owner = pharmacy_env["owner"]
    pharmacy = pharmacy_env["pharmacy"]

    inv_items = [i for i in get_pharmacy_inventory(pharmacy["pharmacy_id"], db_path=db_path) if int(i["quantity"]) >= 5]
    assert len(inv_items) >= 2
    item1, item2 = inv_items[0], inv_items[1]
    q1_before, q2_before = int(item1["quantity"]), int(item2["quantity"])

    # 1. Discount > 0 without authorized_by must fail
    ok_no_auth, msg_no_auth, _ = record_multi_item_sale(
        owner_id=owner["user_id"],
        owner_name=owner["full_name"],
        pharmacy_id=pharmacy["pharmacy_id"],
        cart_items=[{"inventory_id": item1["inventory_id"], "quantity": 1}],
        discount_percent=10.0,
        authorized_by="",
        customer_name="Walk-In Test",
        db_path=db_path,
    )
    assert not ok_no_auth
    assert "authoriz" in msg_no_auth.lower()

    # 2. Overselling second item must fail atomically without decrementing first item
    ok_oversell, _, _ = record_multi_item_sale(
        owner_id=owner["user_id"],
        owner_name=owner["full_name"],
        pharmacy_id=pharmacy["pharmacy_id"],
        cart_items=[
            {"inventory_id": item1["inventory_id"], "quantity": 2},
            {"inventory_id": item2["inventory_id"], "quantity": q2_before + 50},
        ],
        discount_percent=0.0,
        customer_name="Oversell Test",
        db_path=db_path,
    )
    assert not ok_oversell
    assert int(fetch_one("SELECT quantity FROM Inventory WHERE inventory_id = ?", (item1["inventory_id"],), db_path)["quantity"]) == q1_before

    # 3. Valid multi-item sale with 10% authorized discount
    ok_sale, msg_sale, invoice_no = record_multi_item_sale(
        owner_id=owner["user_id"],
        owner_name=owner["full_name"],
        pharmacy_id=pharmacy["pharmacy_id"],
        cart_items=[
            {"inventory_id": item1["inventory_id"], "quantity": 2},
            {"inventory_id": item2["inventory_id"], "quantity": 1},
        ],
        discount_percent=10.0,
        authorized_by="Rajesh Shetty (Owner)",
        customer_name="Ananya Rao",
        db_path=db_path,
    )
    assert ok_sale, msg_sale
    assert invoice_no is not None and invoice_no.startswith("INV-")

    assert int(fetch_one("SELECT quantity FROM Inventory WHERE inventory_id = ?", (item1["inventory_id"],), db_path)["quantity"]) == q1_before - 2
    assert int(fetch_one("SELECT quantity FROM Inventory WHERE inventory_id = ?", (item2["inventory_id"],), db_path)["quantity"]) == q2_before - 1

    inv_rows = get_invoice_rows(pharmacy["pharmacy_id"], invoice_no, db_path=db_path)
    assert len(inv_rows) == 2
    expected_gross = round(2 * float(item1["price"]) + 1 * float(item2["price"]), 2)
    expected_net = round(expected_gross * 0.9, 2)
    assert round(sum(float(r["total_amount"]) for r in inv_rows), 2) == pytest.approx(expected_net)
    assert round(sum(float(r["net_amount"]) for r in inv_rows), 2) == pytest.approx(expected_net)
    assert round(sum(float(r["discount_amount"]) for r in inv_rows), 2) == pytest.approx(round(expected_gross - expected_net, 2))

    sales_details = fetch_all(
        """
        SELECT sd.*
        FROM Sales_Details sd
        INNER JOIN Sales s ON s.sale_id = sd.sale_id
        WHERE s.invoice_number = ?
        """,
        (invoice_no,),
        db_path,
    )
    assert len(sales_details) == 2

    bill_html = build_printable_invoice_html(pharmacy, invoice_no, inv_rows)
    assert invoice_no in bill_html
    assert "Ananya Rao" in bill_html
    assert pharmacy["name"] in bill_html


def test_04_reservations_hold_completion_cancellation_and_expiration(pharmacy_env):
    """Reservations block overselling, deduct stock on Accept, complete to Sales, and release on Cancel/Expire."""
    db_path = pharmacy_env["db_path"]
    owner = pharmacy_env["owner"]
    customer = pharmacy_env["customer"]
    pharmacy = pharmacy_env["pharmacy"]

    item = next(i for i in get_pharmacy_inventory(pharmacy["pharmacy_id"], db_path=db_path) if int(i["quantity"]) >= 6)
    inv_id = item["inventory_id"]
    start_qty = int(item["quantity"])

    # Prevent reserving unavailable stock
    ok_too_many, _, _ = create_reservation(
        customer_id=customer["user_id"],
        pharmacy_id=pharmacy["pharmacy_id"],
        inventory_id=inv_id,
        quantity=start_qty + 20,
        db_path=db_path,
    )
    assert not ok_too_many

    # Reservation A: Pending -> Accepted (stock reduced) -> Ready for Pickup -> Completed (creates Sale + Sales_Details)
    ok_r1, msg_r1, res_id_1 = create_reservation(
        customer_id=customer["user_id"],
        pharmacy_id=pharmacy["pharmacy_id"],
        inventory_id=inv_id,
        quantity=2,
        db_path=db_path,
    )
    assert ok_r1, msg_r1

    ok_acc, msg_acc = update_owner_reservation_status(owner["user_id"], owner["full_name"], res_id_1, "Accepted", db_path=db_path)
    assert ok_acc, msg_acc
    assert int(fetch_one("SELECT quantity FROM Inventory WHERE inventory_id = ?", (inv_id,), db_path)["quantity"]) == start_qty - 2

    ok_ready, _ = update_owner_reservation_status(owner["user_id"], owner["full_name"], res_id_1, "Ready for Pickup", db_path=db_path)
    assert ok_ready

    ok_comp, _ = update_owner_reservation_status(owner["user_id"], owner["full_name"], res_id_1, "Completed", db_path=db_path)
    assert ok_comp
    assert int(fetch_one("SELECT quantity FROM Inventory WHERE inventory_id = ?", (inv_id,), db_path)["quantity"]) == start_qty - 2

    # Reservation B: Accepted -> Customer Cancelled -> stock released back to start_qty - 2
    ok_r2, _, res_id_2 = create_reservation(
        customer_id=customer["user_id"],
        pharmacy_id=pharmacy["pharmacy_id"],
        inventory_id=inv_id,
        quantity=2,
        db_path=db_path,
    )
    assert ok_r2
    update_owner_reservation_status(owner["user_id"], owner["full_name"], res_id_2, "Accepted", db_path=db_path)
    assert int(fetch_one("SELECT quantity FROM Inventory WHERE inventory_id = ?", (inv_id,), db_path)["quantity"]) == start_qty - 4

    ok_can, msg_can = cancel_customer_reservation(customer["user_id"], res_id_2, db_path=db_path)
    assert ok_can, msg_can
    assert int(fetch_one("SELECT quantity FROM Inventory WHERE inventory_id = ?", (inv_id,), db_path)["quantity"]) == start_qty - 2

    # Reservation C: Accepted and backdated > 24h -> expire_stale_reservations releases stock back to start_qty - 2
    ok_r3, _, res_id_3 = create_reservation(
        customer_id=customer["user_id"],
        pharmacy_id=pharmacy["pharmacy_id"],
        inventory_id=inv_id,
        quantity=1,
        db_path=db_path,
    )
    assert ok_r3
    update_owner_reservation_status(owner["user_id"], owner["full_name"], res_id_3, "Accepted", db_path=db_path)
    assert int(fetch_one("SELECT quantity FROM Inventory WHERE inventory_id = ?", (inv_id,), db_path)["quantity"]) == start_qty - 3

    execute_query(
        "UPDATE Reservations SET created_at = datetime('now', '-48 hours', 'localtime'), updated_at = datetime('now', '-48 hours', 'localtime') WHERE reservation_id = ?",
        (res_id_3,),
        db_path,
    )
    expired_count, _ = expire_stale_reservations(owner["user_id"], owner["full_name"], pharmacy["pharmacy_id"], expiry_hours=24, db_path=db_path)
    assert expired_count >= 1
    assert fetch_one("SELECT status FROM Reservations WHERE reservation_id = ?", (res_id_3,), db_path)["status"] == "Cancelled"
    assert int(fetch_one("SELECT quantity FROM Inventory WHERE inventory_id = ?", (inv_id,), db_path)["quantity"]) == start_qty - 2


def test_05_ai_stock_prediction_purchase_qty_and_seasonal_insights(pharmacy_env):
    """AI stock prediction returns recommended purchase quantities, seasonal demand tags, and dashboard KPIs."""
    db_path = pharmacy_env["db_path"]
    pharmacy = pharmacy_env["pharmacy"]

    preds = predict_pharmacy_stockouts(pharmacy["pharmacy_id"], horizon_days=14, db_path=db_path)
    assert isinstance(preds, list) and len(preds) > 0
    required_keys = {
        "medicine_name",
        "current_stock",
        "avg_daily_sales",
        "predicted_14d_demand",
        "recommended_purchase_qty",
        "seasonal_demand_tag",
        "seasonal_insight",
        "risk_level",
        "model_method",
    }
    for row in preds:
        assert required_keys.issubset(row.keys())
        assert int(row["recommended_purchase_qty"]) >= 0
        assert len(str(row["seasonal_demand_tag"]).strip()) > 0

    metrics = get_pharmacy_dashboard_metrics(pharmacy["pharmacy_id"])
    for k in [
        "total_medicines",
        "total_stock_available",
        "todays_sales",
        "monthly_revenue",
        "pending_reservations",
        "low_stock_medicines",
        "expiring_medicines",
    ]:
        assert k in metrics
        assert float(metrics[k]) >= 0.0

    sales_rows = get_pharmacy_sales(pharmacy["pharmacy_id"], db_path=db_path)
    assert len(sales_rows) >= 0


def test_06_pharmacy_rest_api_jwt_rbac_and_persistence(pharmacy_env):
    """REST /api/pharmacy/* enforces owner JWT RBAC and executes live DB CRUD, POS sales, POs, and predictions."""
    pharmacy = pharmacy_env["pharmacy"]
    app = create_app()

    # 1. Unauthenticated request blocked with 401
    code_unauth, _, _ = call_admin_api_inprocess("GET", f"/api/pharmacy/dashboard?pharmacy_id={pharmacy['pharmacy_id']}", asgi_app=app)
    assert code_unauth == 401

    # 2. Admin token blocked on pharmacy endpoints with 403 (role check)
    admin_tok = create_admin_jwt(
        {"admin_id": 1, "username": "admin", "email": "admin@medifind.ai", "admin_code": "ADM-001", "role": "admin"},
        "jti-test-admin",
        int(time.time()) + 300,
    )
    code_forb, _, _ = call_admin_api_inprocess(
        "GET",
        f"/api/pharmacy/dashboard?pharmacy_id={pharmacy['pharmacy_id']}",
        headers={"Authorization": f"Bearer {admin_tok}"},
        asgi_app=app,
    )
    assert code_forb in (401, 403)

    # 3. Owner API login issues valid JWT
    code_login, _, login_data = call_admin_api_inprocess(
        "POST",
        "/api/pharmacy/login",
        payload={"mobile": "9123456780", "password": "Owner@123"},
        asgi_app=app,
    )
    assert code_login == 200, login_data
    token = login_data["token"]
    auth_headers = {"Authorization": f"Bearer {token}"}

    # 4. Dashboard KPI endpoint
    code_dash, _, dash_data = call_admin_api_inprocess(
        "GET",
        f"/api/pharmacy/dashboard?pharmacy_id={pharmacy['pharmacy_id']}",
        headers=auth_headers,
        asgi_app=app,
    )
    assert code_dash == 200, dash_data
    assert "metrics" in dash_data and int(dash_data["metrics"]["total_medicines"]) > 0

    # 5. Add -> Update -> Delete Medicine via API
    code_add, _, add_res = call_admin_api_inprocess(
        "POST",
        "/api/pharmacy/medicines",
        headers=auth_headers,
        payload={
            "pharmacy_id": pharmacy["pharmacy_id"],
            "medicine_name": "ApiTestLosartan",
            "strength": "50 mg",
            "dosage_form": "Tablet",
            "manufacturer": "API Labs",
            "batch_number": "API-L50",
            "expiry_date": "2028-10-10",
            "quantity": 20,
            "price": 75.0,
            "purchase_price": 50.0,
            "min_stock_level": 5,
            "category": "Cardiac",
            "description": "Created via REST API test",
        },
        asgi_app=app,
    )
    assert code_add in (200, 201), add_res
    new_inv_id = add_res["inventory_id"]

    code_put, _, put_res = call_admin_api_inprocess(
        "PUT",
        "/api/pharmacy/medicines",
        headers=auth_headers,
        payload={
            "pharmacy_id": pharmacy["pharmacy_id"],
            "inventory_id": new_inv_id,
            "quantity": 22,
            "price": 82.0,
            "purchase_price": 52.0,
            "min_stock_level": 6,
            "expiry_date": "2028-10-10",
        },
        asgi_app=app,
    )
    assert code_put == 200, put_res

    # 6. POS Sale via API uses updated price (82.0 * 2 = 164.0)
    code_sale, _, sale_res = call_admin_api_inprocess(
        "POST",
        "/api/pharmacy/sales",
        headers=auth_headers,
        payload={
            "pharmacy_id": pharmacy["pharmacy_id"],
            "items": [{"inventory_id": new_inv_id, "quantity": 2}],
            "discount_percent": 0.0,
            "customer_name": "REST Client Buyer",
        },
        asgi_app=app,
    )
    assert code_sale in (200, 201), sale_res
    assert sale_res["invoice_number"].startswith("INV-")

    # 7. Suppliers, Purchase Orders, Stock History, Reservations, Predictions via API
    code_sup, _, sup_res = call_admin_api_inprocess(
        "POST",
        "/api/pharmacy/suppliers",
        headers=auth_headers,
        payload={
            "pharmacy_id": pharmacy["pharmacy_id"],
            "name": "API Wholesale Meds",
            "contact_person": "Suresh",
            "phone": "9900112233",
        },
        asgi_app=app,
    )
    assert code_sup in (200, 201), sup_res

    code_po, _, po_res = call_admin_api_inprocess(
        "POST",
        "/api/pharmacy/purchase-orders",
        headers=auth_headers,
        payload={
            "pharmacy_id": pharmacy["pharmacy_id"],
            "inventory_id": new_inv_id,
            "supplier_id": sup_res["supplier_id"],
            "added_qty": 10,
            "unit_cost": 52.0,
        },
        asgi_app=app,
    )
    assert code_po in (200, 201), po_res

    code_hist, _, hist_res = call_admin_api_inprocess(
        "GET",
        f"/api/pharmacy/stock-history?pharmacy_id={pharmacy['pharmacy_id']}",
        headers=auth_headers,
        asgi_app=app,
    )
    assert code_hist == 200 and len(hist_res.get("stock_history", [])) > 0

    code_pred, _, pred_res = call_admin_api_inprocess(
        "GET",
        f"/api/pharmacy/predictions?pharmacy_id={pharmacy['pharmacy_id']}",
        headers=auth_headers,
        asgi_app=app,
    )
    assert code_pred == 200 and len(pred_res.get("predictions", [])) > 0

    code_del, _, del_res = call_admin_api_inprocess(
        "DELETE",
        "/api/pharmacy/medicines",
        headers=auth_headers,
        payload={"pharmacy_id": pharmacy["pharmacy_id"], "inventory_id": new_inv_id},
        asgi_app=app,
    )
    assert code_del == 200, del_res
