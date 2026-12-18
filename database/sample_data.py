"""Seed clearly labelled DEMO DATA for MediFind AI."""

from datetime import date, datetime, timedelta
import math
from pathlib import Path
from typing import Optional

from authentication.security import hash_password
from database.db import fetch_all, fetch_one, transaction


EXTRA_DEMO_SHOP_NAMES: tuple[str, ...] = (
    "Arogya Seva Medical Store [DEMO]",
    "Lifeline 24x7 Chemists [DEMO]",
    "Cauvery Care Pharmacy [DEMO]",
    "Sanjeevani Generic Kendra [DEMO]",
    "Vidhana Care & Cure Pharmacy [DEMO]",
    "Bengaluru VitalMed Chemist [DEMO]",
)

DEMO_SHOP_PLACEMENTS: dict[str, tuple[float, float, str, str]] = {
    "Sri Lakshmi Jan Aushadhi Kendra [DEMO]": (0.55, 35.0, "19, 1st Main Generic Kendra", "08041120003"),
    "GreenCare Wellness Pharmacy [DEMO]": (0.95, 125.0, "72, Cross Road Wellness Hub", "08041120004"),
    "HealthFirst Community Pharmacy [DEMO]": (1.40, 80.0, "124, Main Avenue Pharmacy", "08041120001"),
    "Namma Bengaluru Medicos [DEMO]": (1.85, 215.0, "48, 80 Feet Plaza Medicos", "08041120002"),
}

_DEFAULT_ANCHOR_LAT = 12.9716
_DEFAULT_ANCHOR_LON = 77.5946


def _offset_coords(center_lat: float, center_lon: float, dist_km: float, bearing_deg: float) -> tuple[float, float]:
    """Compute realistic nearby lat/lon coordinates offset by dist_km and bearing_deg."""
    rad = math.radians(bearing_deg)
    d_lat = (dist_km * math.cos(rad)) / 110.574
    d_lon = (dist_km * math.sin(rad)) / (111.320 * max(0.2, math.cos(math.radians(center_lat))))
    return round(float(center_lat) + d_lat, 6), round(float(center_lon) + d_lon, 6)


def ensure_core_demo_pharmacies(db_path: Optional[str | Path] = None) -> None:
    """Keep only the 4 core Approved [DEMO] pharmacies within 5 km (removing the 6 extra demo shops)."""
    meds = fetch_all(
        "SELECT medicine_id, name, strength FROM Medicines ORDER BY medicine_id ASC",
        db_path=db_path,
    )
    today = date.today()
    now_dt = datetime.now()
    exp_far = (today + timedelta(days=340)).strftime("%Y-%m-%d")
    exp_mid = (today + timedelta(days=190)).strftime("%Y-%m-%d")
    recent_ts = (now_dt - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")

    with transaction(db_path) as conn:
        # Remove the 6 extra [DEMO] shops without touching real pharmacies or core 4 demo shops
        placeholders = ",".join("?" for _ in EXTRA_DEMO_SHOP_NAMES)
        conn.execute(
            f"DELETE FROM Pharmacies WHERE is_demo_data = 1 AND name IN ({placeholders})",
            EXTRA_DEMO_SHOP_NAMES,
        )

        # Backfill PIN codes if empty and keep core 4 Approved [DEMO] shops within 5 km
        for orig_name, (dist_km, bearing_deg, _, _) in DEMO_SHOP_PLACEMENTS.items():
            lat, lon = _offset_coords(_DEFAULT_ANCHOR_LAT, _DEFAULT_ANCHOR_LON, dist_km, bearing_deg)
            conn.execute(
                """
                UPDATE Pharmacies
                SET latitude = ?, longitude = ?,
                    pincode = CASE WHEN pincode IS NULL OR pincode = '' THEN '560001' ELSE pincode END,
                    updated_at = ?
                WHERE name = ? AND is_demo_data = 1 AND (
                    pincode = '' OR pincode IS NULL OR latitude IN (12.9784, 12.9352, 12.9299, 13.0031)
                )
                """,
                (lat, lon, recent_ts, orig_name),
            )

        if not meds:
            return

        # Ensure all 4 core Approved demo shops carry baseline inventory across core medicines
        base_prices = [19.0, 31.0, 52.0, 18.0, 82.0, 114.0, 39.0, 96.0, 21.0, 158.0, 54.0, 138.0, 94.0, 26.0]
        all_approved_demo = conn.execute(
            "SELECT pharmacy_id, name FROM Pharmacies WHERE is_demo_data = 1 AND status = 'Approved' ORDER BY pharmacy_id ASC"
        ).fetchall()
        for shop_idx, ph_row in enumerate(all_approved_demo):
            pid = int(ph_row["pharmacy_id"])
            for med_idx, med_row in enumerate(meds):
                mid = int(med_row["medicine_id"])
                exists = conn.execute(
                    "SELECT inventory_id FROM Inventory WHERE pharmacy_id = ? AND medicine_id = ? LIMIT 1",
                    (pid, mid),
                ).fetchone()
                if exists is not None:
                    continue
                b_price = base_prices[med_idx % len(base_prices)]
                price = round(b_price + ((shop_idx % 4) - 1) * 1.5, 2)
                qty = 24 + ((shop_idx * 13 + med_idx * 7) % 100)
                exp_dt = exp_far if med_idx % 2 == 0 else exp_mid
                batch = f"DM{pid:02d}-M{mid:02d}"
                conn.execute(
                    """
                    INSERT INTO Inventory (pharmacy_id, medicine_id, batch_number, expiry_date, quantity, price, min_stock_level, is_demo_data, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, 15, 1, ?)
                    """,
                    (pid, mid, batch, exp_dt, qty, max(10.0, price), recent_ts),
                )


def ensure_ten_demo_pharmacies(db_path: Optional[str | Path] = None) -> None:
    """Backwards-compatible alias calling ensure_core_demo_pharmacies."""
    ensure_core_demo_pharmacies(db_path=db_path)


def sync_demo_pharmacies_for_location(
    center_lat: float,
    center_lon: float,
    place_label: str = "Selected Location",
    db_path: Optional[str | Path] = None,
) -> None:
    """Reposition the 10 Approved [DEMO] pharmacies smoothly within 5 km around center_lat/center_lon."""
    ensure_ten_demo_pharmacies(db_path=db_path)
    clean_place = (place_label or "Selected Location").split("(")[0].strip() or "Selected Location"
    with transaction(db_path) as conn:
        for shop_name, (dist_km, bearing_deg, street, _) in DEMO_SHOP_PLACEMENTS.items():
            lat, lon = _offset_coords(center_lat, center_lon, dist_km, bearing_deg)
            addr_pin = "560066" if "whitefield" in clean_place.lower() else "560038" if "indiranagar" in clean_place.lower() else "560034" if "koramangala" in clean_place.lower() else "560011" if "jayanagar" in clean_place.lower() else "560003" if "malleswaram" in clean_place.lower() else "560100" if "electronic" in clean_place.lower() else "560102" if "hsr" in clean_place.lower() else "560064" if "yelahanka" in clean_place.lower() else "560050" if "banashankari" in clean_place.lower() else "560001"
            addr = f"{street}, Near {clean_place}, Bengaluru {addr_pin} [DEMO]"
            conn.execute(
                """
                UPDATE Pharmacies
                SET latitude = ?, longitude = ?, address = ?, pincode = ?
                WHERE name = ? AND is_demo_data = 1
                """,
                (lat, lon, addr, addr_pin, shop_name),
            )


REAL_DEMO_MEDICINES: list[tuple[str, str, str, str, str, str, str, int, float, int, int]] = [
    # (name, kannada_name, aliases, strength, dosage_form, manufacturer, category, requires_rx, price_per_pack, qty, min_stock)
    ("Dolo 650", "ಡೋಲೋ 650", "Dolo 650 Tablet, Fever Tablet", "650 mg", "Tablet", "Micro Labs", "Analgesic & Antipyretic", 0, 33.50, 85, 20),
    ("Crocin Advance", "ಕ್ರೋಸಿನ್ ಅಡ್ವಾನ್ಸ್", "Crocin Fast Release", "500 mg", "Tablet", "Haleon", "Analgesic & Antipyretic", 0, 20.00, 95, 25),
    ("Calpol 500", "ಕ್ಯಾಲ್ಪೋಲ್ 500", "Calpol Tablet", "500 mg", "Tablet", "GSK", "Analgesic & Antipyretic", 0, 19.50, 75, 20),
    ("Augmentin 625 Duo", "ಆಗ್ಮೆಂಟಿನ್ 625", "Amoxycillin Clavulanate 625", "625 mg", "Tablet", "GSK", "Antibiotic", 1, 223.00, 42, 12),
    ("Azithral 500", "ಅಜಿಥ್ರಾಲ್ 500", "Azee 500 Pack", "500 mg", "Tablet", "Alembic", "Antibiotic", 1, 132.00, 38, 12),
    ("Pan-D", "ಪ್ಯಾನ್-ಡಿ", "Pantoprazole Domperidone SR", "40 mg / 30 mg", "Capsule", "Alkem", "Gastrointestinal", 1, 199.00, 64, 15),
    ("Omez 20", "ಒಮೆಜ್ 20", "Omeprazole 20 Capsule", "20 mg", "Capsule", "Dr. Reddy's", "Gastrointestinal", 0, 62.00, 70, 15),
    ("Rantac 150", "ರ‍್ಯಾಂಟ್ಯಾಕ್ 150", "Ranitidine 150", "150 mg", "Tablet", "JB Chemicals", "Gastrointestinal", 0, 42.00, 90, 20),
    ("Montair LC", "ಮಾಂಟೇರ್ ಎಲ್‌ಸಿ", "Montelukast Levocetirizine", "10 mg / 5 mg", "Tablet", "Cipla", "Allergy & Respiratory", 1, 215.00, 52, 15),
    ("Allegra 120", "ಅಲೆಗ್ರಾ 120", "Fexofenadine 120", "120 mg", "Tablet", "Sanofi", "Antihistamine", 0, 218.00, 48, 12),
    ("Shelcal 500", "ಶೆಲ್ಕಾಲ್ 500", "Calcium Vitamin D3 Tablet", "500 mg", "Tablet", "Torrent", "Supplements", 0, 144.00, 66, 15),
    ("Neurobion Forte", "ನ್ಯೂರೋಬಯಾನ್ ಫೋರ್ಟ್", "Vitamin B12 B-Complex", "B-Complex", "Tablet", "Procter & Gamble", "Supplements", 0, 42.00, 110, 25),
    ("Zincovit", "ಜಿಂಕೋವಿಟ್", "Multivitamin Zinc Tablet", "Multivitamin", "Tablet", "Apex Labs", "Supplements", 0, 110.00, 88, 20),
    ("Becosules Z", "ಬಿಕೋಸುಲ್ಸ್ ಝಡ್", "Vitamin B Complex Zinc", "B-Complex + Vit C", "Capsule", "Pfizer", "Supplements", 0, 54.00, 105, 25),
    ("Limcee", "ಲಿಮ್ಸೀ 500", "Vitamin C Chewable", "500 mg", "Tablet", "Abbott", "Supplements", 0, 24.50, 120, 25),
    ("Glycomet-GP 1", "ಗ್ಲೈಕೋಮೆಟ್ ಜಿಪಿ 1", "Glimepiride Metformin", "500 mg / 1 mg", "Tablet", "USV", "Diabetes Care", 1, 138.00, 55, 15),
    ("Telma 40", "ಟೆಲ್ಮಾ 40", "Telmisartan 40 Tablet", "40 mg", "Tablet", "Glenmark", "Cardiac Care", 1, 182.00, 62, 15),
    ("Amlong 5", "ಆಮ್ಲಾಂಗ್ 5", "Amlodipine 5 Tablet", "5 mg", "Tablet", "Micro Labs", "Cardiac Care", 1, 36.00, 74, 18),
    ("Ecosprin 75", "ಇಕೋಸ್ಪ್ರಿನ್ 75", "Aspirin Low Dose 75", "75 mg", "Tablet", "USV", "Cardiac Care", 1, 5.50, 140, 30),
    ("Thyronorm 50", "ಥೈರೋನಾರ್ಮ್ 50", "Levothyroxine 50 mcg", "50 mcg", "Tablet", "Abbott", "Thyroid Care", 1, 195.00, 46, 12),
    ("Meftal-Spas", "ಮೆಫ್ಟಾಲ್ ಸ್ಪಾಸ್", "Mefenamic Acid Dicyclomine", "250 mg / 10 mg", "Tablet", "Blue Cross", "Pain Relief", 0, 56.00, 60, 15),
    ("Combiflam", "ಕಾಂಬಿಫ್ಲಾಮ್", "Pain Relief Strip", "400 mg / 325 mg", "Tablet", "Sanofi", "Pain Relief", 0, 46.00, 95, 20),
    ("Saridon", "ಸಾರಿಡಾನ್", "Headache Relief Tablet", "250 mg / 150 mg", "Tablet", "Bayer", "Pain Relief", 0, 43.00, 80, 20),
    ("Sinarest New", "ಸಿನಾರೆಸ್ಟ್ ನ್ಯೂ", "Cold & Nasal Relief", "500 mg / 10 mg", "Tablet", "Centaur", "Cough & Cold", 0, 118.00, 68, 15),
    ("Cheston Cold", "ಚೆಸ್ಟನ್ ಕೋಲ್ಡ್", "Cold Relief Tablet", "5 mg / 10 mg", "Tablet", "Cipla", "Cough & Cold", 0, 52.00, 72, 15),
    ("Digene Gel Mint", "ಡೈಜೀನ್ ಜೆಲ್", "Antacid Mint Bottle", "200 ml", "Syrup", "Abbott", "Gastrointestinal", 0, 148.00, 34, 10),
    ("Volini Pain Relief Spray", "ವೋಲಿನಿ ಸ್ಪ್ರೇ", "Muscle Pain Relief Spray", "60 g", "Inhaler", "Sun Pharma", "Pain Relief", 0, 210.00, 28, 8),
    ("Betadine Antiseptic Ointment", "ಬೆಟಾಡಿನ್ ಆಯಿಂಟ್ಮೆಂಟ್", "Povidone Iodine Ointment", "15 g", "Ointment", "Win-Medicare", "First Aid", 0, 115.00, 40, 10),
]


def ensure_expanded_demo_medicines(db_path: Optional[str | Path] = None) -> None:
    """Idempotently seed 28 real medicines with realistic price per pack into demo stores."""
    exp_date = (date.today() + timedelta(days=360)).strftime("%Y-%m-%d")
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with transaction(db_path) as conn:
        ph_rows = conn.execute(
            "SELECT pharmacy_id FROM Pharmacies WHERE is_demo_data = 1 AND status = 'Approved' ORDER BY pharmacy_id"
        ).fetchall()
        if not ph_rows:
            return

        for idx, item in enumerate(REAL_DEMO_MEDICINES, start=1):
            name, kn, aliases, strength, form, mfg, cat, rx, price, qty, min_stk = item
            med = conn.execute(
                "SELECT medicine_id FROM Medicines WHERE lower(name) = lower(?) AND lower(strength) = lower(?) AND lower(dosage_form) = lower(?)",
                (name, strength, form),
            ).fetchone()
            if med is None:
                cur = conn.execute(
                    """
                    INSERT INTO Medicines (name, kannada_name, aliases, strength, dosage_form, manufacturer, category, description, requires_prescription, is_demo_data)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                    """,
                    (name, kn, aliases, strength, form, mfg, cat, f"{cat} pack ({strength} {form}) by {mfg}", rx),
                )
                med_id = int(cur.lastrowid)
            else:
                med_id = int(med["medicine_id"])

            buy_price = round(float(price) * 0.76, 2)
            for p_offset, ph in enumerate(ph_rows):
                pid = int(ph["pharmacy_id"])
                inv_exists = conn.execute(
                    "SELECT inventory_id, price FROM Inventory WHERE pharmacy_id = ? AND medicine_id = ? LIMIT 1",
                    (pid, med_id),
                ).fetchone()
                if inv_exists is None:
                    adj_price = round(float(price) + (p_offset * 1.0 if p_offset % 2 == 1 else 0.0), 2)
                    adj_qty = max(min_stk + 5, int(qty) - p_offset * 4)
                    conn.execute(
                        """
                        INSERT INTO Inventory (
                            pharmacy_id, medicine_id, batch_number, expiry_date,
                            quantity, purchase_price, price, min_stock_level, is_demo_data, updated_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                        """,
                        (pid, med_id, f"DM{pid:02d}-R{idx:02d}", exp_date, adj_qty, buy_price, adj_price, min_stk, now_str),
                    )
                elif float(inv_exists["price"] or 0.0) <= 0.0:
                    conn.execute(
                        "UPDATE Inventory SET price = ?, purchase_price = ? WHERE inventory_id = ?",
                        (price, buy_price, inv_exists["inventory_id"]),
                    )


def ensure_pharmacy_ops_seed(db_path: Optional[str | Path] = None) -> None:
    """Idempotently populate Pharmacy_Owner profiles, default Suppliers, purchase prices, and sale invoice numbers."""
    with transaction(db_path) as conn:
        owners = conn.execute(
            "SELECT user_id, full_name, mobile, is_demo_data FROM Users WHERE role = 'pharmacy_owner'"
        ).fetchall()
        for idx, ow in enumerate(owners, start=1):
            exists = conn.execute(
                "SELECT owner_profile_id FROM Pharmacy_Owner WHERE user_id = ?",
                (ow["user_id"],),
            ).fetchone()
            if exists is None:
                clean_slug = ow["full_name"].lower().split()[0]
                conn.execute(
                    """
                    INSERT INTO Pharmacy_Owner (user_id, full_name, mobile, email, license_number, gstin, is_demo_data)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ow["user_id"],
                        ow["full_name"],
                        ow["mobile"],
                        f"{clean_slug}@pharmacy.medifind.ai",
                        f"KA-BLR-DL-{1000 + idx}",
                        f"29ABCDE{1230 + idx}F1Z5",
                        ow["is_demo_data"],
                    ),
                )

        # Backfill purchase_price and description defaults on demo records cleanly in Python (MySQL + SQLite portable)
        conn.execute("UPDATE Inventory SET purchase_price = ROUND(price * 0.76, 2) WHERE purchase_price = 0")
        meds_blank = conn.execute(
            "SELECT medicine_id, category, strength, dosage_form, manufacturer FROM Medicines WHERE description = '' OR description IS NULL"
        ).fetchall()
        for mb in meds_blank:
            mfg_txt = (mb["manufacturer"] or "").strip() or "Standard Pharma"
            desc_txt = f"{mb['category']} formulation ({mb['strength']} {mb['dosage_form']}) by {mfg_txt}"
            conn.execute("UPDATE Medicines SET description = ? WHERE medicine_id = ?", (desc_txt, mb["medicine_id"]))

        sales_blank = conn.execute(
            "SELECT sale_id, sale_date, total_amount FROM Sales WHERE invoice_number = '' OR invoice_number IS NULL"
        ).fetchall()
        for sb in sales_blank:
            day_str = str(sb["sale_date"] or "").replace("-", "")
            inv_no = f"INV-{day_str}-{int(sb['sale_id']):04d}"
            conn.execute(
                "UPDATE Sales SET invoice_number = ?, net_amount = ? WHERE sale_id = ?",
                (inv_no, sb["total_amount"], sb["sale_id"]),
            )

        # Ensure initial demo Suppliers for pharmacies without suppliers
        ph_rows = conn.execute("SELECT pharmacy_id, name FROM Pharmacies WHERE is_demo_data = 1").fetchall()
        for ph in ph_rows:
            has_sup = conn.execute(
                "SELECT supplier_id FROM Suppliers WHERE pharmacy_id = ? LIMIT 1",
                (ph["pharmacy_id"],),
            ).fetchone()
            if has_sup is None:
                conn.execute(
                    """
                    INSERT INTO Suppliers (pharmacy_id, name, contact_person, phone, email, address, is_demo_data)
                    VALUES (?, ?, ?, ?, ?, ?, 1)
                    """,
                    (
                        ph["pharmacy_id"],
                        "Karnataka Pharma Distributors [DEMO]",
                        "Anand Murthy",
                        "08022214455",
                        "orders@kpdemo.example",
                        "Sultanpet Main Road, Bengaluru 560053",
                    ),
                )

    ensure_expanded_demo_medicines(db_path=db_path)


def seed_demo_data(db_path: Optional[str | Path] = None) -> None:
    """Populate initial demo users, admin, pharmacies, medicines, inventory, and sales if empty."""
    from utils.config import get_env

    default_admin_email = get_env("DEFAULT_ADMIN_EMAIL", "admin@medifind.ai").lower()
    existing_admin = fetch_one("SELECT admin_id, email, admin_code, role, email_verified, phone_verified FROM Admins LIMIT 1", db_path=db_path)
    if existing_admin is not None:
        if not (existing_admin.get("email") or "").strip() or not (existing_admin.get("admin_code") or "").strip() or not existing_admin.get("email_verified"):
            with transaction(db_path) as conn:
                conn.execute(
                    """
                    UPDATE Admins
                    SET email = CASE WHEN email IS NULL OR email = '' THEN ? ELSE email END,
                        admin_code = CASE WHEN admin_code IS NULL OR admin_code = '' THEN 'ADM-001' ELSE admin_code END,
                        role = CASE WHEN role IS NULL OR role = '' OR role = 'admin' THEN 'super_admin' ELSE role END,
                        email_verified = 1,
                        phone_verified = 1,
                        approval_status = 'Approved'
                    WHERE admin_id = ?
                    """,
                    (default_admin_email, existing_admin["admin_id"]),
                )
        ensure_ten_demo_pharmacies(db_path=db_path)
        ensure_pharmacy_ops_seed(db_path=db_path)
        return

    today = date.today()
    now_dt = datetime.now()

    with transaction(db_path) as conn:
        # 1. Default Super-Admin (never publicly self-registered without invitation/approval)
        conn.execute(
            """
            INSERT INTO Admins (admin_code, full_name, username, mobile, email, password_hash, role, email_verified, phone_verified, approval_status, is_active)
            VALUES (?, ?, ?, ?, ?, ?, 'super_admin', 1, 1, 'Approved', 1)
            """,
            ("ADM-001", "MediFind Platform Admin", "admin", "9000000001", default_admin_email, hash_password("Admin@123")),
        )

        # 2. Demo Customers & Pharmacy Owners
        cust_pw = hash_password("Customer@123")
        owner_pw = hash_password("Owner@123")

        customers = [
            ("Aarav Sharma [DEMO]", "9876543210", cust_pw, "customer", 1, 1, (now_dt - timedelta(days=18)).strftime("%Y-%m-%d %H:%M:%S")),
            ("Divya Nair [DEMO]", "9876543211", cust_pw, "customer", 1, 1, (now_dt - timedelta(days=11)).strftime("%Y-%m-%d %H:%M:%S")),
            ("Kiran Gowda [DEMO]", "9876543212", cust_pw, "customer", 1, 1, (now_dt - timedelta(days=5)).strftime("%Y-%m-%d %H:%M:%S")),
        ]
        customer_ids = []
        for full_name, mobile, pw_hash, role, active, demo_flag, created in customers:
            cur = conn.execute(
                """
                INSERT INTO Users (full_name, mobile, password_hash, role, is_active, is_demo_data, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (full_name, mobile, pw_hash, role, active, demo_flag, created, created),
            )
            customer_ids.append(cur.lastrowid)

        owners = [
            ("Rajeshwari Rao [DEMO]", "9123456780", owner_pw, "pharmacy_owner", 1, 1, (now_dt - timedelta(days=25)).strftime("%Y-%m-%d %H:%M:%S")),
            ("Suresh Hegde [DEMO]", "9123456781", owner_pw, "pharmacy_owner", 1, 1, (now_dt - timedelta(days=19)).strftime("%Y-%m-%d %H:%M:%S")),
            ("Meenakshi Iyer [DEMO]", "9123456782", owner_pw, "pharmacy_owner", 1, 1, (now_dt - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")),
        ]
        owner_ids = []
        for full_name, mobile, pw_hash, role, active, demo_flag, created in owners:
            cur = conn.execute(
                """
                INSERT INTO Users (full_name, mobile, password_hash, role, is_active, is_demo_data, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (full_name, mobile, pw_hash, role, active, demo_flag, created, created),
            )
            owner_ids.append(cur.lastrowid)

        # 3. Demo Pharmacies (4 Approved, 1 Pending)
        pharmacies_seed = [
            (
                owner_ids[0],
                "HealthFirst Community Pharmacy [DEMO]",
                "124, 100 Feet Road, Indiranagar, Bengaluru 560038",
                "Bengaluru",
                "08041120001",
                12.9784,
                77.6408,
                "Approved",
                (now_dt - timedelta(days=24)).strftime("%Y-%m-%d %H:%M:%S"),
            ),
            (
                owner_ids[0],
                "Namma Bengaluru Medicos [DEMO]",
                "48, 80 Feet Road, Koramangala 4th Block, Bengaluru 560034",
                "Bengaluru",
                "08041120002",
                12.9352,
                77.6245,
                "Approved",
                (now_dt - timedelta(days=20)).strftime("%Y-%m-%d %H:%M:%S"),
            ),
            (
                owner_ids[1],
                "Sri Lakshmi Jan Aushadhi Kendra [DEMO]",
                "19, 11th Main Road, Jayanagar 4th Block, Bengaluru 560011",
                "Bengaluru",
                "08041120003",
                12.9299,
                77.5848,
                "Approved",
                (now_dt - timedelta(days=18)).strftime("%Y-%m-%d %H:%M:%S"),
            ),
            (
                owner_ids[2],
                "GreenCare Wellness Pharmacy [DEMO]",
                "72, Sampige Road, Malleswaram 8th Cross, Bengaluru 560003",
                "Bengaluru",
                "08041120004",
                13.0031,
                77.5643,
                "Approved",
                (now_dt - timedelta(days=14)).strftime("%Y-%m-%d %H:%M:%S"),
            ),
            (
                owner_ids[2],
                "Sahyadri Herbal & Medicals [DEMO]",
                "310, 27th Main Road, HSR Layout Sector 2, Bengaluru 560102",
                "Bengaluru",
                "08041120005",
                12.9121,
                77.6446,
                "Pending",
                (now_dt - timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S"),
            ),
        ]
        pharmacy_ids = []
        for row in pharmacies_seed:
            pin_tok = next((tok for tok in reversed(str(row[2]).split()) if len(tok) == 6 and tok.isdigit()), "560001")
            cur = conn.execute(
                """
                INSERT INTO Pharmacies (owner_id, name, address, city, pincode, contact_number, latitude, longitude, status, is_demo_data, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (row[0], row[1], row[2], row[3], pin_tok, row[4], row[5], row[6], row[7], row[8], row[8]),
            )
            pharmacy_ids.append(cur.lastrowid)

        # 4. Demo Medicines (distinct strength and dosage forms)
        medicines_seed = [
            ("Paracetamol", "ಪ್ಯಾರಸಿಟಮಾಲ್", "Dolo 500, Crocin 500, Calpol 500, Acetaminophen", "500 mg", "Tablet", "Micro Labs", "Analgesic & Antipyretic", 0),
            ("Paracetamol", "ಪ್ಯಾರಸಿಟಮಾಲ್ 650", "Dolo 650, Crocin Advance, P-650", "650 mg", "Tablet", "Micro Labs", "Analgesic & Antipyretic", 0),
            ("Paracetamol", "ಪ್ಯಾರಸಿಟಮಾಲ್ ಸಿರಪ್", "Calpol Syrup, Crocin Syrup, Pediatric Paracetamol", "250 mg/5 ml", "Syrup", "GSK", "Pediatric Antipyretic", 0),
            ("Cetirizine", "ಸೆಟಿರಿಜಿನ್", "Cetzine, Okacet, Zyrtec, Allergy Tablet", "10 mg", "Tablet", "Dr. Reddy's", "Antihistamine", 0),
            ("Amoxicillin", "ಅಮೋಕ್ಸಿಸಿಲಿನ್", "Mox 500, Novamox", "500 mg", "Capsule", "Sun Pharma", "Antibiotic", 1),
            ("Azithromycin", "ಅಜಿಥ್ರೋಮೈಸಿನ್", "Azee 500, Azithral 500", "500 mg", "Tablet", "Cipla", "Antibiotic", 1),
            ("Metformin", "ಮೆಟ್‌ಫಾರ್ಮಿನ್", "Glycomet 500, Glucophage", "500 mg", "Tablet", "USV", "Diabetes Care", 1),
            ("Pantoprazole", "ಪ್ಯಾಂಟೊಪ್ರಾಜೋಲ್", "Pan 40, Pantocid 40", "40 mg", "Tablet", "Alkem", "Gastrointestinal", 1),
            ("ORS Oral Rehydration Salts", "ಓಆರ್‌ಎಸ್ ಪುಡಿ", "Electral, ORS Sachet, Oral Rehydration", "20.5 g", "Powder", "FDC Ltd", "Hydration", 0),
            ("Salbutamol", "ಸಾಲ್ಬುಟಮಾಲ್ ಇನ್ಹೇಲರ್", "Asthalin Inhaler, Ventolin", "100 mcg", "Inhaler", "Cipla", "Respiratory", 1),
            ("Atorvastatin", "ಅಟೋರ್ವಾಸ್ಟಾಟಿನ್", "Atorva 10, Tonact 10", "10 mg", "Tablet", "Zydus", "Cardiac & Cholesterol", 1),
            ("Vitamin D3", "ವಿಟಮಿನ್ ಡಿ3", "Uprise D3, Cholecalciferol", "60000 IU", "Capsule", "Alkem", "Supplements", 0),
            ("Dextromethorphan", "ಕೆಮ್ಮಿನ ಸಿರಪ್", "Dry Cough Syrup, Benadryl DR", "10 mg/5 ml", "Syrup", "Johnson & Johnson", "Cough & Cold", 0),
            ("Ibuprofen", "ಐಬುಪ್ರೊಫೆನ್", "Brufen 400", "400 mg", "Tablet", "Abbott", "Pain Relief", 0),
        ]
        medicine_ids = []
        for med in medicines_seed:
            cur = conn.execute(
                """
                INSERT INTO Medicines (name, kannada_name, aliases, strength, dosage_form, manufacturer, category, requires_prescription, is_demo_data)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
                """,
                med,
            )
            medicine_ids.append(cur.lastrowid)

        # Helper date strings
        exp_far = (today + timedelta(days=365)).strftime("%Y-%m-%d")
        exp_mid = (today + timedelta(days=180)).strftime("%Y-%m-%d")
        exp_soon = (today + timedelta(days=18)).strftime("%Y-%m-%d")
        exp_past = (today - timedelta(days=12)).strftime("%Y-%m-%d")
        recent_ts = (now_dt - timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S")
        outdated_ts = (now_dt - timedelta(days=22)).strftime("%Y-%m-%d %H:%M:%S")

        # 5. Demo Inventory across pharmacies
        # Format: (pharmacy_idx, med_idx, batch, expiry, qty, price, min_stock, updated_at)
        inventory_seed = [
            # Pharmacy 0: HealthFirst Community Pharmacy
            (0, 0, "HF-PCM500-A", exp_far, 120, 22.00, 25, recent_ts),
            (0, 1, "HF-PCM650-B", exp_far, 18, 34.00, 25, recent_ts),   # Low stock + active sales -> High ML stockout risk
            (0, 2, "HF-PCMSYR-C", exp_mid, 35, 58.00, 10, recent_ts),
            (0, 3, "HF-CET10-D", exp_far, 42, 18.50, 15, recent_ts),
            (0, 4, "HF-AMX500-E", exp_mid, 55, 86.00, 15, recent_ts),
            (0, 7, "HF-PAN40-F", exp_far, 28, 112.00, 20, recent_ts),
            (0, 8, "HF-ORS-G", exp_soon, 60, 21.00, 15, recent_ts),     # Near expiry alert
            (0, 11, "HF-VITD3-H", exp_far, 9, 145.00, 12, recent_ts),   # Low stock (sparse sales -> DEMO ESTIMATE)
            (0, 12, "HF-COUGH-I", exp_mid, 22, 98.00, 10, recent_ts),

            # Pharmacy 1: Namma Bengaluru Medicos
            (1, 0, "NB-PCM500-A", exp_far, 90, 20.50, 20, recent_ts),
            (1, 1, "NB-PCM650-B", exp_far, 75, 33.50, 20, recent_ts),
            (1, 3, "NB-CET10-C", exp_mid, 65, 19.00, 15, recent_ts),
            (1, 5, "NB-AZI500-D", exp_far, 30, 118.00, 10, recent_ts),
            (1, 6, "NB-MET500-E", exp_far, 110, 44.00, 25, recent_ts),
            (1, 9, "NB-SALB-F", exp_mid, 8, 165.00, 10, recent_ts),     # Low stock
            (1, 13, "NB-IBU400-G", exp_past, 14, 28.00, 10, outdated_ts), # Expired + outdated update for Admin monitor

            # Pharmacy 2: Sri Lakshmi Jan Aushadhi Kendra
            (2, 0, "SL-PCM500-A", exp_far, 200, 14.00, 30, recent_ts),
            (2, 1, "SL-PCM650-B", exp_far, 140, 24.00, 25, recent_ts),
            (2, 2, "SL-PCMSYR-C", exp_mid, 45, 42.00, 10, recent_ts),
            (2, 6, "SL-MET500-D", exp_far, 160, 28.00, 30, recent_ts),
            (2, 7, "SL-PAN40-E", exp_far, 95, 65.00, 20, recent_ts),
            (2, 10, "SL-ATOR10-F", exp_far, 80, 52.00, 20, recent_ts),

            # Pharmacy 3: GreenCare Wellness Pharmacy
            (3, 0, "GC-PCM500-A", exp_far, 64, 23.00, 15, outdated_ts),  # Outdated inventory update
            (3, 3, "GC-CET10-B", exp_far, 50, 20.00, 12, recent_ts),
            (3, 8, "GC-ORS-C", exp_far, 85, 22.00, 20, recent_ts),
            (3, 11, "GC-VITD3-D", exp_far, 40, 140.00, 10, recent_ts),
            (3, 12, "GC-COUGH-E", exp_mid, 19, 105.00, 10, recent_ts),

            # Pharmacy 4: Sahyadri Herbal & Medicals (Pending approval)
            (4, 0, "SH-PCM500-A", exp_far, 50, 21.00, 15, recent_ts),
            (4, 8, "SH-ORS-B", exp_far, 40, 20.00, 10, recent_ts),
        ]

        inv_map: dict[tuple[int, int], tuple[int, float]] = {}
        for ph_idx, med_idx, batch, exp, qty, price, min_lvl, upd in inventory_seed:
            cur = conn.execute(
                """
                INSERT INTO Inventory (pharmacy_id, medicine_id, batch_number, expiry_date, quantity, price, min_stock_level, is_demo_data, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (pharmacy_ids[ph_idx], medicine_ids[med_idx], batch, exp, qty, price, min_lvl, upd),
            )
            inv_map[(ph_idx, med_idx)] = (cur.lastrowid, price)

        # 6. Historical Demo Sales (21 days for ML stock-out forecasting)
        # Increasing trend for Paracetamol 650 mg at Pharmacy 0 to showcase real Scikit-learn trend!
        for days_ago in range(21, 0, -1):
            sale_day = (today - timedelta(days=days_ago)).strftime("%Y-%m-%d")
            sale_ts = f"{sale_day} 18:15:00"

            # Paracetamol 650 mg (med 1) at Pharmacy 0: steady growth 4..10 units/day
            qty_650 = 4 + ((21 - days_ago) // 4) + (days_ago % 2)
            inv_id_650, price_650 = inv_map[(0, 1)]
            conn.execute(
                """
                INSERT INTO Sales (pharmacy_id, inventory_id, medicine_id, quantity_sold, unit_price, total_amount, sale_date, recorded_by, is_demo_data, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (pharmacy_ids[0], inv_id_650, medicine_ids[1], qty_650, price_650, round(qty_650 * price_650, 2), sale_day, owner_ids[0], sale_ts),
            )

            # Paracetamol 500 mg (med 0) at Pharmacy 0: ~5-7 units/day
            qty_500 = 5 + (days_ago % 3)
            inv_id_500, price_500 = inv_map[(0, 0)]
            conn.execute(
                """
                INSERT INTO Sales (pharmacy_id, inventory_id, medicine_id, quantity_sold, unit_price, total_amount, sale_date, recorded_by, is_demo_data, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (pharmacy_ids[0], inv_id_500, medicine_ids[0], qty_500, price_500, round(qty_500 * price_500, 2), sale_day, owner_ids[0], sale_ts),
            )

            # Cetirizine 10 mg (med 3) at Pharmacy 0: ~3-5 units/day
            qty_cet = 3 + (days_ago % 3)
            inv_id_cet, price_cet = inv_map[(0, 3)]
            conn.execute(
                """
                INSERT INTO Sales (pharmacy_id, inventory_id, medicine_id, quantity_sold, unit_price, total_amount, sale_date, recorded_by, is_demo_data, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (pharmacy_ids[0], inv_id_cet, medicine_ids[3], qty_cet, price_cet, round(qty_cet * price_cet, 2), sale_day, owner_ids[0], sale_ts),
            )

            # Pantoprazole 40 mg (med 7) at Pharmacy 0: ~2-4 units/day
            if days_ago % 2 == 0 or days_ago < 10:
                qty_pan = 2 + (days_ago % 3)
                inv_id_pan, price_pan = inv_map[(0, 7)]
                conn.execute(
                    """
                    INSERT INTO Sales (pharmacy_id, inventory_id, medicine_id, quantity_sold, unit_price, total_amount, sale_date, recorded_by, is_demo_data, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                    """,
                    (pharmacy_ids[0], inv_id_pan, medicine_ids[7], qty_pan, price_pan, round(qty_pan * price_pan, 2), sale_day, owner_ids[0], sale_ts),
                )

            # Pharmacy 1 & 2 periodic sales for rich analytics
            if days_ago % 2 == 1:
                inv_id_p1, price_p1 = inv_map[(1, 1)]
                conn.execute(
                    """
                    INSERT INTO Sales (pharmacy_id, inventory_id, medicine_id, quantity_sold, unit_price, total_amount, sale_date, recorded_by, is_demo_data, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                    """,
                    (pharmacy_ids[1], inv_id_p1, medicine_ids[1], 4, price_p1, round(4 * price_p1, 2), sale_day, owner_ids[0], sale_ts),
                )
                inv_id_p2, price_p2 = inv_map[(2, 0)]
                conn.execute(
                    """
                    INSERT INTO Sales (pharmacy_id, inventory_id, medicine_id, quantity_sold, unit_price, total_amount, sale_date, recorded_by, is_demo_data, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                    """,
                    (pharmacy_ids[2], inv_id_p2, medicine_ids[0], 8, price_p2, round(8 * price_p2, 2), sale_day, owner_ids[1], sale_ts),
                )

        # Sparse sales (2 data points only) for Vitamin D3 at Pharmacy 0 to show DEMO ESTIMATE fallback
        for d_ago in (6, 2):
            s_day = (today - timedelta(days=d_ago)).strftime("%Y-%m-%d")
            inv_id_vit, price_vit = inv_map[(0, 11)]
            conn.execute(
                """
                INSERT INTO Sales (pharmacy_id, inventory_id, medicine_id, quantity_sold, unit_price, total_amount, sale_date, recorded_by, is_demo_data, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (pharmacy_ids[0], inv_id_vit, medicine_ids[11], 2, price_vit, round(2 * price_vit, 2), s_day, owner_ids[0], f"{s_day} 15:00:00"),
            )

        # 7. Demo Reservations
        res_seed = [
            (customer_ids[0], pharmacy_ids[0], "Pending", "Demo Prepaid", "DEMO-PAY-1001", 68.00, "Pickup around 6 PM", (now_dt - timedelta(hours=4)).strftime("%Y-%m-%d %H:%M:%S")),
            (customer_ids[1], pharmacy_ids[1], "Accepted", "Unpaid", "", 67.00, "Need bill copy", (now_dt - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")),
            (customer_ids[2], pharmacy_ids[2], "Completed", "Demo Prepaid", "DEMO-PAY-0987", 56.00, "Collected at counter", (now_dt - timedelta(days=3)).strftime("%Y-%m-%d %H:%M:%S")),
        ]
        res_ids = []
        for row in res_seed:
            cur = conn.execute(
                """
                INSERT INTO Reservations (customer_id, pharmacy_id, status, prepayment_status, prepayment_ref, total_amount, notes, is_demo_data, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (*row, row[7]),
            )
            res_ids.append(cur.lastrowid)

        res_items = [
            (res_ids[0], inv_map[(0, 1)][0], medicine_ids[1], 2, inv_map[(0, 1)][1]),
            (res_ids[1], inv_map[(1, 1)][0], medicine_ids[1], 2, inv_map[(1, 1)][1]),
            (res_ids[2], inv_map[(2, 0)][0], medicine_ids[0], 4, inv_map[(2, 0)][1]),
        ]
        for r_item in res_items:
            conn.execute(
                """
                INSERT INTO Reservation_Items (reservation_id, inventory_id, medicine_id, quantity, unit_price)
                VALUES (?, ?, ?, ?, ?)
                """,
                r_item,
            )

        # 8. Demo Search Logs
        search_logs = [
            (customer_ids[0], "Paracetmol", "Paracetamol", medicine_ids[0], "en", 4),
            (customer_ids[1], "Dolo 650", "Paracetamol", medicine_ids[1], "en", 3),
            (customer_ids[2], "ಪ್ಯಾರಸಿಟಮಾಲ್", "Paracetamol", medicine_ids[0], "kn", 4),
            (customer_ids[0], "Cetirizine", "Cetirizine", medicine_ids[3], "en", 3),
            (customer_ids[1], "ORS", "ORS Oral Rehydration Salts", medicine_ids[8], "en", 2),
        ]
        for s_row in search_logs:
            conn.execute(
                """
                INSERT INTO Medicine_Search_Logs (user_id, query_text, normalized_query, matched_medicine_id, search_language, result_count, is_demo_data)
                VALUES (?, ?, ?, ?, ?, ?, 1)
                """,
                s_row,
            )

        # 9. Demo Complaint
        conn.execute(
            """
            INSERT INTO Complaints (user_id, pharmacy_id, subject, description, status, admin_notes, is_demo_data)
            VALUES (?, ?, ?, ?, 'Open', '', 1)
            """,
            (
                customer_ids[1],
                pharmacy_ids[3],
                "Verify stock timestamp on GreenCare Wellness [DEMO]",
                "Stock count showed updated 3 weeks ago; requesting routine admin reminder for pharmacy inventory sync.",
            ),
        )

        # 10. Demo Activity Logs (never stores passwords or OTPs)
        logs_seed = [
            (customer_ids[0], "customer", "Aarav Sharma [DEMO]", None, "Customer Registration", "Demo customer account seeded."),
            (owner_ids[0], "pharmacy_owner", "Rajeshwari Rao [DEMO]", pharmacy_ids[0], "Pharmacy Registration", "HealthFirst Community Pharmacy [DEMO] registered and approved."),
            (1, "admin", "MediFind Platform Admin", pharmacy_ids[0], "Pharmacy Approval", "Approved HealthFirst Community Pharmacy [DEMO] for marketplace listing."),
            (owner_ids[2], "pharmacy_owner", "Meenakshi Iyer [DEMO]", pharmacy_ids[4], "Pharmacy Registration", "Sahyadri Herbal & Medicals [DEMO] submitted for admin approval."),
            (customer_ids[0], "customer", "Aarav Sharma [DEMO]", pharmacy_ids[0], "Reservation Created", "Created reservation #1 for Paracetamol 650 mg Tablet (Qty: 2)."),
        ]
        for log_row in logs_seed:
            conn.execute(
                """
                INSERT INTO Activity_Logs (actor_id, actor_role, actor_name, pharmacy_id, activity_type, description)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                log_row,
            )

    ensure_ten_demo_pharmacies(db_path=db_path)
    ensure_pharmacy_ops_seed(db_path=db_path)
