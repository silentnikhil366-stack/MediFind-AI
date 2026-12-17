"""Seed clearly labelled DEMO DATA for MediFind AI."""

from datetime import date, datetime, timedelta
import math
from pathlib import Path
from typing import Optional

from authentication.security import hash_password
from database.db import fetch_all, fetch_one, transaction


DEMO_SHOP_PLACEMENTS: dict[str, tuple[float, float, str, str]] = {
    "Sri Lakshmi Jan Aushadhi Kendra [DEMO]": (0.55, 35.0, "19, 1st Main Generic Kendra", "08041120003"),
    "GreenCare Wellness Pharmacy [DEMO]": (0.95, 125.0, "72, Cross Road Wellness Hub", "08041120004"),
    "HealthFirst Community Pharmacy [DEMO]": (1.40, 80.0, "124, Main Avenue Pharmacy", "08041120001"),
    "Namma Bengaluru Medicos [DEMO]": (1.85, 215.0, "48, 80 Feet Plaza Medicos", "08041120002"),
    "Arogya Seva Medical Store [DEMO]": (2.30, 350.0, "14, Circle Medical Store", "08041120006"),
    "Lifeline 24x7 Chemists [DEMO]": (2.80, 265.0, "88, Market Square Corner", "08041120007"),
    "Cauvery Care Pharmacy [DEMO]": (3.30, 310.0, "215, Park View Enclave", "08041120008"),
    "Sanjeevani Generic Kendra [DEMO]": (3.80, 175.0, "63, Ring Road Cross", "08041120009"),
    "Vidhana Care & Cure Pharmacy [DEMO]": (4.25, 58.0, "301, Avenue Junction", "08041120010"),
    "Bengaluru VitalMed Chemist [DEMO]": (4.75, 200.0, "9, Link Road Chemists", "08041120011"),
}

_DEFAULT_ANCHOR_LAT = 12.9716
_DEFAULT_ANCHOR_LON = 77.5946


def _offset_coords(center_lat: float, center_lon: float, dist_km: float, bearing_deg: float) -> tuple[float, float]:
    """Compute realistic nearby lat/lon coordinates offset by dist_km and bearing_deg."""
    rad = math.radians(bearing_deg)
    d_lat = (dist_km * math.cos(rad)) / 110.574
    d_lon = (dist_km * math.sin(rad)) / (111.320 * max(0.2, math.cos(math.radians(center_lat))))
    return round(float(center_lat) + d_lat, 6), round(float(center_lon) + d_lon, 6)


def ensure_ten_demo_pharmacies(db_path: Optional[str | Path] = None) -> None:
    """Idempotently ensure all 10 Approved [DEMO] pharmacies and broad catalog stock exist."""
    marker = fetch_one(
        "SELECT pharmacy_id FROM Pharmacies WHERE name = ?",
        ("Arogya Seva Medical Store [DEMO]",),
        db_path=db_path,
    )
    if marker is not None:
        return

    owners = fetch_all(
        "SELECT user_id FROM Users WHERE role = 'pharmacy_owner' AND is_demo_data = 1 ORDER BY user_id ASC",
        db_path=db_path,
    )
    if not owners:
        return
    owner_ids = [int(o["user_id"]) for o in owners]

    meds = fetch_all(
        "SELECT medicine_id, name, strength FROM Medicines ORDER BY medicine_id ASC",
        db_path=db_path,
    )
    if not meds:
        return

    today = date.today()
    now_dt = datetime.now()
    exp_far = (today + timedelta(days=340)).strftime("%Y-%m-%d")
    exp_mid = (today + timedelta(days=190)).strftime("%Y-%m-%d")
    recent_ts = (now_dt - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")

    extra_shops = [
        ("Arogya Seva Medical Store [DEMO]", owner_ids[0 % len(owner_ids)]),
        ("Lifeline 24x7 Chemists [DEMO]", owner_ids[1 % len(owner_ids)]),
        ("Cauvery Care Pharmacy [DEMO]", owner_ids[2 % len(owner_ids)]),
        ("Sanjeevani Generic Kendra [DEMO]", owner_ids[0 % len(owner_ids)]),
        ("Vidhana Care & Cure Pharmacy [DEMO]", owner_ids[1 % len(owner_ids)]),
        ("Bengaluru VitalMed Chemist [DEMO]", owner_ids[2 % len(owner_ids)]),
    ]

    with transaction(db_path) as conn:
        # Place original 4 approved demo shops within 5 km of default anchor
        for orig_name in (
            "Sri Lakshmi Jan Aushadhi Kendra [DEMO]",
            "GreenCare Wellness Pharmacy [DEMO]",
            "HealthFirst Community Pharmacy [DEMO]",
            "Namma Bengaluru Medicos [DEMO]",
        ):
            dist_km, bearing_deg, street, _ = DEMO_SHOP_PLACEMENTS[orig_name]
            lat, lon = _offset_coords(_DEFAULT_ANCHOR_LAT, _DEFAULT_ANCHOR_LON, dist_km, bearing_deg)
            conn.execute(
                """
                UPDATE Pharmacies
                SET latitude = ?, longitude = ?, updated_at = ?
                WHERE name = ? AND is_demo_data = 1
                """,
                (lat, lon, recent_ts, orig_name),
            )

        # Insert 6 additional approved demo pharmacies (total = 10 approved within 5 km)
        new_shop_ids: list[tuple[int, str]] = []
        for idx, (shop_name, owner_id) in enumerate(extra_shops, start=6):
            dist_km, bearing_deg, street, phone = DEMO_SHOP_PLACEMENTS[shop_name]
            lat, lon = _offset_coords(_DEFAULT_ANCHOR_LAT, _DEFAULT_ANCHOR_LON, dist_km, bearing_deg)
            addr = f"{street}, Near Bengaluru Central, Bengaluru 560001"
            cur = conn.execute(
                """
                INSERT INTO Pharmacies (owner_id, name, address, city, contact_number, latitude, longitude, status, is_demo_data, created_at, updated_at)
                VALUES (?, ?, ?, 'Bengaluru', ?, ?, ?, 'Approved', 1, ?, ?)
                """,
                (owner_id, shop_name, addr, phone, lat, lon, recent_ts, recent_ts),
            )
            new_shop_ids.append((int(cur.lastrowid), shop_name))

        # Populate realistic varied stock across all 10 approved demo pharmacies so searches match multiple 5 km shops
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
                # Ensure all 10 shops stock core fever/allergy/ORS medicines (first 4 + rotated specialties)
                if med_idx >= 4 and ((shop_idx + med_idx) % 2 == 1 and med_idx % 3 != 0):
                    continue
                b_price = base_prices[med_idx % len(base_prices)]
                price = round(b_price + ((shop_idx % 5) - 2) * 1.5, 2)
                qty = 24 + ((shop_idx * 13 + med_idx * 7) % 120)
                exp_dt = exp_far if med_idx % 2 == 0 else exp_mid
                batch = f"DM{pid:02d}-M{mid:02d}"
                conn.execute(
                    """
                    INSERT INTO Inventory (pharmacy_id, medicine_id, batch_number, expiry_date, quantity, price, min_stock_level, is_demo_data, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, 15, 1, ?)
                    """,
                    (pid, mid, batch, exp_dt, qty, max(10.0, price), recent_ts),
                )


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
            addr = f"{street}, Near {clean_place} [DEMO]"
            conn.execute(
                """
                UPDATE Pharmacies
                SET latitude = ?, longitude = ?, address = ?
                WHERE name = ? AND is_demo_data = 1
                """,
                (lat, lon, addr, shop_name),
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

        # Backfill purchase_price and description defaults on demo records
        conn.execute("UPDATE Inventory SET purchase_price = ROUND(price * 0.76, 2) WHERE purchase_price = 0;")
        conn.execute(
            "UPDATE Medicines SET description = category || ' formulation (' || strength || ' ' || dosage_form || ') by ' || COALESCE(NULLIF(manufacturer, ''), 'Standard Pharma') WHERE description = '';"
        )
        conn.execute(
            "UPDATE Sales SET invoice_number = 'INV-' || REPLACE(sale_date, '-', '') || '-' || PRINTF('%04d', sale_id), net_amount = total_amount WHERE invoice_number = '';"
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
            cur = conn.execute(
                """
                INSERT INTO Pharmacies (owner_id, name, address, city, contact_number, latitude, longitude, status, is_demo_data, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (*row, row[8]),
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
