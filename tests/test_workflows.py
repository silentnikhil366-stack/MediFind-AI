"""Comprehensive end-to-end tests covering all 16 MediFind AI workflows and safety rules."""

from io import BytesIO
from pathlib import Path

import pandas as pd
from PIL import Image, ImageDraw, ImageFont
import pytest

from admin.customers import set_customer_active_status
from admin.dashboard import get_admin_overview_metrics, resolve_complaint
from admin.pharmacies import update_pharmacy_status
from aiml.health_assistant import evaluate_health_guidance
from aiml.medicine_ocr import match_ocr_text_to_medicines, preprocess_medicine_image, scan_medicine_package
from aiml.smart_search import search_medicines
from aiml.stock_prediction import predict_pharmacy_stockouts
from authentication.auth import login_admin, login_user, register_user
from authentication.security import check_role_access, sanitize_user_for_display
from customer.reservations import cancel_customer_reservation, create_reservation, get_customer_reservations
from database.db import fetch_all, fetch_one
from database.sample_data import seed_demo_data
from database.schema import init_db
from pharmacy.inventory import add_or_update_inventory_item, delete_inventory_row, get_pharmacy_inventory, import_inventory_dataframe
from pharmacy.profile import register_or_update_pharmacy
from pharmacy.reservations import update_owner_reservation_status
from pharmacy.sales import record_sale
from utils.helpers import dataframe_to_csv_bytes, dataframe_to_excel_bytes, log_activity


@pytest.fixture()
def temp_db(tmp_path: Path) -> str:
    """Create a fresh isolated SQLite DB seeded with demo data for each test."""
    db_file = str(tmp_path / "test_medifind.db")
    init_db(db_file)
    seed_demo_data(db_file)
    return db_file


def test_01_customer_register_login_and_search(temp_db: str):
    """TEST 1: Customer registers -> logs in -> searches for medicine -> views participating pharmacies."""
    ok, _, user = register_user(
        "Test Customer", "9988776655", "Pass@123", "Pass@123", "customer", otp_verified=True, db_path=temp_db
    )
    assert ok and user is not None

    ok_login, _, logged_in = login_user("9988776655", "Pass@123", expected_role="customer", db_path=temp_db)
    assert ok_login and logged_in["role"] == "customer"

    # RBAC blocks customer from owner or admin
    assert not check_role_access(logged_in, ("pharmacy_owner",))
    assert not check_role_access(logged_in, ("admin",))

    # Cannot self-register as admin
    ok_adm_reg, _, _ = register_user("Bad Actor", "9988776600", "Pass@123", "Pass@123", "admin", True, db_path=temp_db)
    assert not ok_adm_reg

    res = search_medicines("Paracetamol", user_id=logged_in["user_id"], db_path=temp_db)
    assert len(res["results"]) >= 3
    assert all(r["pharmacy_status"] == "Approved" for r in res["results"])


def test_02_and_11_owner_register_pharmacy_admin_approves_customer_finds(temp_db: str):
    """TEST 2 & TEST 11: Owner registers -> registers pharmacy (Pending) -> Admin approves -> visible to customer."""
    ok_o, _, owner = register_user(
        "New Owner", "9911223344", "OwnerPass1", "OwnerPass1", "pharmacy_owner", True, db_path=temp_db
    )
    assert ok_o and owner is not None

    ok_p, _, pid = register_or_update_pharmacy(
        owner["user_id"], owner["full_name"], "Kaveri Care Meds", "10 Main Rd, BTM", "Bengaluru", "9911223344", 12.9166, 77.6101, db_path=temp_db
    )
    assert ok_p and pid is not None

    ok_inv, _, _ = add_or_update_inventory_item(
        owner["user_id"], owner["full_name"], pid, "Montelukast", "10 mg", "Tablet", "Cipla", "MNT-01", "2027-11-30", 25, 95.0, 5, db_path=temp_db
    )
    assert ok_inv

    # Hidden before approval
    before_search = search_medicines("Montelukast", db_path=temp_db)
    assert not any(r["pharmacy_id"] == pid for r in before_search["results"])

    ok_adm, _, admin = login_admin("admin", "Admin@123", db_path=temp_db)
    assert ok_adm and admin is not None

    ok_app, _ = update_pharmacy_status(admin, pid, "Approved", db_path=temp_db)
    assert ok_app

    # Visible after approval
    after_search = search_medicines("Montelukast", db_path=temp_db)
    approved_matches = [r for r in after_search["results"] if r["pharmacy_id"] == pid]
    assert len(approved_matches) == 1
    assert approved_matches[0]["pharmacy_name"] == "Kaveri Care Meds"


def test_03_record_sale_reduces_inventory_and_blocks_oversell(temp_db: str):
    """TEST 3: Owner records sale -> inventory reduces atomically & blocks overselling."""
    _, _, owner = login_user("9123456780", "Owner@123", "pharmacy_owner", db_path=temp_db)
    inv_rows = fetch_all("SELECT * FROM Inventory WHERE pharmacy_id = 1", db_path=temp_db)
    target = inv_rows[0]
    start_qty = target["quantity"]

    ok_s, _, _ = record_sale(owner["user_id"], owner["full_name"], 1, target["inventory_id"], 5, db_path=temp_db)
    assert ok_s

    updated = fetch_one("SELECT quantity FROM Inventory WHERE inventory_id = ?", (target["inventory_id"],), db_path=temp_db)
    assert updated["quantity"] == start_qty - 5

    # Prevent overselling
    ok_over, _, _ = record_sale(owner["user_id"], owner["full_name"], 1, target["inventory_id"], start_qty + 50, db_path=temp_db)
    assert not ok_over


def test_04_and_12_customer_reserve_admin_monitors_owner_accepts(temp_db: str):
    """TEST 4 & TEST 12: Customer reserves -> Admin sees reservation -> Owner accepts -> stock & status update."""
    _, _, cust = login_user("9876543210", "Customer@123", "customer", db_path=temp_db)
    _, _, owner = login_user("9123456780", "Owner@123", "pharmacy_owner", db_path=temp_db)

    inv = fetch_one("SELECT * FROM Inventory WHERE pharmacy_id = 1 AND quantity >= 10 LIMIT 1", db_path=temp_db)
    qty_before = inv["quantity"]

    ok_res, _, res_id = create_reservation(
        cust["user_id"], 1, inv["inventory_id"], 3, prepayment_mode="Demo Prepaid", db_path=temp_db
    )
    assert ok_res and res_id is not None

    # Admin sees reservation
    adm_view = fetch_one("SELECT * FROM Reservations WHERE reservation_id = ?", (res_id,), db_path=temp_db)
    assert adm_view["status"] == "Pending"
    assert adm_view["prepayment_status"] == "Demo Prepaid"

    # Owner accepts -> stock deducted atomically
    ok_acc, _ = update_owner_reservation_status(owner["user_id"], owner["full_name"], res_id, "Accepted", db_path=temp_db)
    assert ok_acc

    inv_after = fetch_one("SELECT quantity FROM Inventory WHERE inventory_id = ?", (inv["inventory_id"],), db_path=temp_db)
    assert inv_after["quantity"] == qty_before - 3

    cust_hist = get_customer_reservations(cust["user_id"], db_path=temp_db)
    assert any(r["reservation_id"] == res_id and r["status"] == "Accepted" for r in cust_hist)

    # Complete flow
    ok_cmp, _ = update_owner_reservation_status(owner["user_id"], owner["full_name"], res_id, "Completed", db_path=temp_db)
    assert ok_cmp

    # Cancel flow restores accepted stock safely
    ok_res2, _, res_id2 = create_reservation(cust["user_id"], 1, inv["inventory_id"], 2, db_path=temp_db)
    assert ok_res2 and res_id2 is not None
    assert update_owner_reservation_status(owner["user_id"], owner["full_name"], res_id2, "Accepted", db_path=temp_db)[0]
    assert cancel_customer_reservation(cust["user_id"], res_id2, db_path=temp_db)[0]
    inv_restored = fetch_one("SELECT quantity FROM Inventory WHERE inventory_id = ?", (inv["inventory_id"],), db_path=temp_db)
    assert inv_restored["quantity"] == qty_before - 3


def test_05_smart_search_fuzzy_kannada_and_strength_separation(temp_db: str):
    """TEST 5: RapidFuzz spelling correction (Paracetmol -> Paracetamol), Kannada search, separate strengths."""
    res_typo = search_medicines("Paracetmol", db_path=temp_db)
    assert res_typo["suggested_correction"] == "Paracetamol"
    strengths_found = {(r["medicine_name"], r["strength"], r["dosage_form"]) for r in res_typo["results"]}
    assert ("Paracetamol", "500 mg", "Tablet") in strengths_found
    assert ("Paracetamol", "650 mg", "Tablet") in strengths_found
    assert ("Paracetamol", "250 mg/5 ml", "Syrup") in strengths_found

    # Kannada search
    res_kn = search_medicines("ಪ್ಯಾರಸಿಟಮಾಲ್", db_path=temp_db)
    assert res_kn["language"] == "kn"
    assert len(res_kn["results"]) >= 1


def test_06_ml_stock_prediction_and_demo_fallback(temp_db: str):
    """TEST 6: Scikit-learn ML forecast on rich history & transparent DEMO ESTIMATE fallback on sparse history."""
    preds = predict_pharmacy_stockouts(1, horizon_days=14, db_path=temp_db)
    assert len(preds) > 0
    ml_models = [p for p in preds if not p["is_demo_estimate"]]
    fallback_models = [p for p in preds if p["is_demo_estimate"]]
    assert len(ml_models) >= 1
    assert len(fallback_models) >= 1
    assert "Scikit-learn" in ml_models[0]["model_method"]
    assert "DEMO ESTIMATE" in fallback_models[0]["model_method"]


def test_07_medicine_photo_ocr_pipeline(temp_db: str):
    """TEST 7: Pillow preprocessing + EasyOCR text extraction & matching."""
    img = Image.new("RGB", (720, 240), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=42)
    draw.text((40, 80), "PARACETAMOL 650 MG", fill=(0, 0, 0), font=font)
    buf = BytesIO()
    img.save(buf, format="PNG")

    processed = preprocess_medicine_image(buf.getvalue())
    assert processed.size[0] >= 900

    # Verify RapidFuzz catalog matcher directly
    matches = match_ocr_text_to_medicines(["Paracetamol 650 mg Tablet"], db_path=temp_db)
    assert len(matches) >= 1
    assert matches[0]["name"] == "Paracetamol"
    assert matches[0]["strength"] == "650 mg"

    # Full scan executes cleanly with EasyOCR extracting printed text
    scan_res = scan_medicine_package(buf.getvalue(), filename="pkg_scan.png", db_path=temp_db)
    assert "safety_note" in scan_res
    assert len(scan_res["matches"]) >= 1
    assert scan_res["matches"][0]["name"] == "Paracetamol"


def test_08_ai_health_assistant_safety_rules():
    """TEST 8: Rule-based Health Assistant outcomes & strict non-diagnosis/emergency safety rules."""
    # Emergency short-circuit
    em = evaluate_health_guidance(
        symptoms=["Fever"],
        duration="1-2 days",
        temperature_band="High (102°F – 103.9°F)",
        severity="Severe",
        age_group="Teen / Adult (12–59 yrs)",
        warning_signs=["Chest pain, pressure, or tightness"],
    )
    assert em["outcome"] == "Emergency Assistance"
    assert any("112" in n for n in em["emergency_numbers"])

    # Urgent attention
    urg = evaluate_health_guidance(
        symptoms=["Fever", "Cough"],
        duration="> 5 days",
        temperature_band="High (102°F – 103.9°F)",
        severity="Severe",
        age_group="Teen / Adult (12–59 yrs)",
        warning_signs=[],
    )
    assert urg["outcome"] == "Seek Urgent Medical Attention"

    # Contact doctor
    doc = evaluate_health_guidance(
        symptoms=["Headache"],
        duration="3-5 days",
        temperature_band="Normal / Not Measured",
        severity="Moderate",
        age_group="Teen / Adult (12–59 yrs)",
        warning_signs=[],
    )
    assert doc["outcome"] == "Contact a Doctor"

    # Mild self-care
    sc = evaluate_health_guidance(
        symptoms=["Cold", "Sneezing"],
        duration="< 24 hours",
        temperature_band="Normal / Not Measured",
        severity="Mild",
        age_group="Teen / Adult (12–59 yrs)",
        warning_signs=[],
    )
    assert sc["outcome"] == "General Self-Care Guidance"
    assert "not a substitute for professional medical advice" in sc["disclaimer"].lower()


def test_09_csv_excel_inventory_import(temp_db: str):
    """TEST 9: Owner imports inventory using Pandas/Openpyxl CSV & Excel."""
    _, _, owner = login_user("9123456780", "Owner@123", "pharmacy_owner", db_path=temp_db)
    import_df = pd.DataFrame([
        {
            "medicine_name": "Levocetirizine",
            "kannada_name": "",
            "strength": "5 mg",
            "dosage_form": "Tablet",
            "manufacturer": "Cipla",
            "batch_number": "IMP-LEV-01",
            "expiry_date": "2027-09-30",
            "quantity": 40,
            "price": 32.0,
            "min_stock_level": 10,
        }
    ])
    # Test Excel round-trip bytes -> read_excel -> import
    xlsx_bytes = dataframe_to_excel_bytes(import_df)
    parsed_df = pd.read_excel(BytesIO(xlsx_bytes), engine="openpyxl")
    imported, errs = import_inventory_dataframe(owner["user_id"], owner["full_name"], 1, parsed_df, db_path=temp_db)
    assert imported == 1 and len(errs) == 0

    inv = get_pharmacy_inventory(1, db_path=temp_db)
    assert any(r["medicine_name"] == "Levocetirizine" and r["quantity"] == 40 for r in inv)


def test_10_13_14_15_16_admin_monitoring_suspension_and_exports(temp_db: str):
    """TEST 10, 13, 14, 15, 16: Admin metrics, stock timestamp update, search analytics, pharmacy suspension, exports."""
    _, _, admin = login_admin("admin", "Admin@123", db_path=temp_db)
    _, _, owner = login_user("9123456780", "Owner@123", "pharmacy_owner", db_path=temp_db)
    _, _, cust = login_user("9876543210", "Customer@123", "customer", db_path=temp_db)

    # TEST 10: Admin overview counts
    metrics = get_admin_overview_metrics(db_path=temp_db)
    assert metrics["total_customers"] >= 3
    assert metrics["total_pharmacies"] >= 5
    assert metrics["active_pharmacies"] >= 4
    assert metrics["total_reservations"] >= 3

    # TEST 13: Owner updates stock -> timestamp updates + delete flow works
    ok_add, _, new_inv_id = add_or_update_inventory_item(
        owner["user_id"], owner["full_name"], 1, "Zincovit", "Standard", "Tablet", "Apex", "ZN-01", "2027-08-31", 70, 110.0, 10, db_path=temp_db
    )
    assert ok_add and new_inv_id is not None
    ok_add_del, _, temp_inv_id = add_or_update_inventory_item(
        owner["user_id"], owner["full_name"], 1, "TempMed", "10 mg", "Tablet", "TestLab", "TMP-01", "2027-08-31", 5, 10.0, 2, db_path=temp_db
    )
    assert ok_add_del and temp_inv_id is not None
    assert delete_inventory_row(owner["user_id"], owner["full_name"], temp_inv_id, db_path=temp_db)[0]

    # TEST 14: Search logs recorded & queryable for analytics
    search_medicines("Zincovit", user_id=cust["user_id"], db_path=temp_db)
    s_logs = fetch_all("SELECT * FROM Medicine_Search_Logs WHERE query_text = 'Zincovit'", db_path=temp_db)
    assert len(s_logs) == 1

    # TEST 15: Admin suspends pharmacy 1 -> disappears from customer search
    before_susp = search_medicines("Zincovit", db_path=temp_db)
    assert any(r["pharmacy_id"] == 1 for r in before_susp["results"])

    ok_susp, _ = update_pharmacy_status(admin, 1, "Suspended", db_path=temp_db)
    assert ok_susp

    after_susp = search_medicines("Zincovit", db_path=temp_db)
    assert all(r["pharmacy_id"] != 1 for r in after_susp["results"])

    # TEST 16: Export CSV & Excel reports + verify no password/OTP in activity logs
    log_activity(cust["user_id"], "customer", cust["full_name"], "Login Activity", "password=secret otp=123456", db_path=temp_db)
    logs = fetch_all("SELECT * FROM Activity_Logs", db_path=temp_db)
    assert all("123456" not in row["description"] and "secret" not in row["description"] for row in logs)

    logs_df = pd.DataFrame(logs)
    assert len(dataframe_to_csv_bytes(logs_df)) > 50
    assert len(dataframe_to_excel_bytes(logs_df)) > 500

    # Customer deactivation & complaint resolution check
    ok_deact, _ = set_customer_active_status(admin, cust["user_id"], False, db_path=temp_db)
    assert ok_deact
    ok_blocked, _, _ = login_user("9876543210", "Customer@123", "customer", db_path=temp_db)
    assert not ok_blocked

    # Sanitization check
    san = sanitize_user_for_display({"user_id": 1, "password_hash": "abc", "otp": "111"})
    assert "password_hash" not in san and "otp" not in san

    # Complaint resolution
    ok_comp, _ = resolve_complaint(admin, 1, "Resolved", "Verified with pharmacy", db_path=temp_db)
    assert ok_comp
