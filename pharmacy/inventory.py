"""Pharmacy Owner Medicine Management, Inventory CRUD, Suppliers, Purchase Orders, Stock History & Imports."""

from datetime import date, timedelta
from html import escape
from io import BytesIO
from pathlib import Path
import secrets
from typing import Any, Optional, Tuple

import pandas as pd
import streamlit as st

from database.db import fetch_all, fetch_one, transaction
from pharmacy.profile import render_pharmacy_selector
from utils.helpers import (
    dataframe_to_csv_bytes,
    dataframe_to_excel_bytes,
    format_inr,
    format_timestamp_short,
    log_activity,
)
from utils.ui_components import render_html, render_kpi_cards, render_section_header
from utils.validators import is_expired, validate_expiry_date, validate_inventory_fields, validate_name

BASE_DIR = Path(__file__).resolve().parent.parent
MED_IMAGES_DIR = BASE_DIR / "data" / "medicine_images"

REQUIRED_IMPORT_COLUMNS = {
    "medicine_name",
    "strength",
    "dosage_form",
    "expiry_date",
    "quantity",
    "price",
}


def _save_medicine_image(image_bytes: Optional[bytes], med_id: int, filename: str = "med.png") -> str:
    """Persist uploaded medicine photo safely under data/medicine_images and return relative path."""
    if not image_bytes:
        return ""
    MED_IMAGES_DIR.mkdir(parents=True, exist_ok=True)
    ext = Path(filename or "med.png").suffix.lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp"):
        ext = ".png"
    target = MED_IMAGES_DIR / f"med_{med_id}_{secrets.token_hex(4)}{ext}"
    target.write_bytes(image_bytes)
    return str(target.relative_to(BASE_DIR)).replace("\\", "/")


def _record_stock_history_conn(
    conn,
    pharmacy_id: int,
    inventory_id: Optional[int],
    medicine_id: int,
    change_type: str,
    qty_before: int,
    qty_after: int,
    reference_note: str,
    actor_id: Optional[int],
    actor_name: str,
) -> None:
    """Insert a Stock_History audit row inside an open transaction."""
    conn.execute(
        """
        INSERT INTO Stock_History (
            pharmacy_id, inventory_id, medicine_id, change_type,
            quantity_change, quantity_before, quantity_after, reference_note, actor_id, actor_name
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            pharmacy_id,
            inventory_id,
            medicine_id,
            change_type,
            int(qty_after) - int(qty_before),
            int(qty_before),
            int(qty_after),
            reference_note,
            actor_id,
            actor_name,
        ),
    )


def add_or_update_inventory_item(
    owner_id: int,
    owner_name: str,
    pharmacy_id: int,
    medicine_name: str,
    strength: str,
    dosage_form: str,
    manufacturer: str,
    batch_number: str,
    expiry_date: str,
    quantity: int,
    price: float,
    min_stock_level: int,
    kannada_name: str = "",
    category: str = "General",
    requires_prescription: bool = False,
    purchase_price: float = 0.0,
    description: str = "",
    image_bytes: Optional[bytes] = None,
    image_filename: str = "",
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, str, Optional[int]]:
    """Add a medicine (distinct by name+strength+dosage_form) and store its inventory batch with purchase price, description & image."""
    ok, msg = validate_inventory_fields(
        medicine_name, strength, dosage_form, expiry_date, quantity, price, min_stock_level
    )
    if not ok:
        return False, msg, None
    try:
        buy_price = float(purchase_price)
    except (TypeError, ValueError):
        return False, "Purchase price must be a valid number.", None
    if buy_price < 0:
        return False, "Purchase price cannot be negative.", None

    ph = fetch_one(
        "SELECT pharmacy_id, name FROM Pharmacies WHERE pharmacy_id = ? AND owner_id = ?",
        (pharmacy_id, owner_id),
        db_path=db_path,
    )
    if ph is None:
        return False, "Unauthorized: you can only manage inventory for your own pharmacies.", None

    clean_name = medicine_name.strip()
    clean_strength = strength.strip()
    clean_form = dosage_form.strip()
    clean_batch = (batch_number or "DEFAULT").strip()
    clean_mfg = (manufacturer or "").strip()
    clean_kn = (kannada_name or "").strip()
    clean_cat = (category or "General").strip()
    clean_desc = (description or "").strip()

    with transaction(db_path) as conn:
        med = conn.execute(
            """
            SELECT medicine_id, image_path FROM Medicines
            WHERE lower(name) = lower(?) AND lower(strength) = lower(?) AND lower(dosage_form) = lower(?)
            """,
            (clean_name, clean_strength, clean_form),
        ).fetchone()

        if med is None:
            cur_med = conn.execute(
                """
                INSERT INTO Medicines (name, kannada_name, aliases, strength, dosage_form, manufacturer, category, description, requires_prescription, is_demo_data)
                VALUES (?, ?, '', ?, ?, ?, ?, ?, ?, 0)
                """,
                (clean_name, clean_kn, clean_strength, clean_form, clean_mfg, clean_cat, clean_desc, int(bool(requires_prescription))),
            )
            med_id = int(cur_med.lastrowid)
        else:
            med_id = int(med["medicine_id"])
            if clean_desc or clean_mfg or clean_cat:
                conn.execute(
                    """
                    UPDATE Medicines
                    SET manufacturer = COALESCE(NULLIF(?, ''), manufacturer),
                        category = COALESCE(NULLIF(?, ''), category),
                        description = COALESCE(NULLIF(?, ''), description)
                    WHERE medicine_id = ?
                    """,
                    (clean_mfg, clean_cat, clean_desc, med_id),
                )

        if image_bytes:
            saved_img = _save_medicine_image(image_bytes, med_id, image_filename)
            if saved_img:
                conn.execute("UPDATE Medicines SET image_path = ? WHERE medicine_id = ?", (saved_img, med_id))

        existing_inv = conn.execute(
            """
            SELECT inventory_id, quantity FROM Inventory
            WHERE pharmacy_id = ? AND medicine_id = ? AND batch_number = ?
            """,
            (pharmacy_id, med_id, clean_batch),
        ).fetchone()

        eff_buy_price = round(buy_price if buy_price > 0 else float(price) * 0.75, 2)
        if existing_inv is None:
            cur_inv = conn.execute(
                """
                INSERT INTO Inventory (pharmacy_id, medicine_id, batch_number, expiry_date, quantity, purchase_price, price, min_stock_level, is_demo_data, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, datetime('now', 'localtime'))
                """,
                (pharmacy_id, med_id, clean_batch, expiry_date.strip(), int(quantity), eff_buy_price, float(price), int(min_stock_level)),
            )
            inv_id = int(cur_inv.lastrowid)
            action_type = "Medicine Addition"
            action_desc = f"Added {clean_name} {clean_strength} {clean_form} (Batch {clean_batch}, Qty {int(quantity)}) to {ph['name']}."
            _record_stock_history_conn(
                conn, pharmacy_id, inv_id, med_id, "Initial Stock", 0, int(quantity), f"Batch {clean_batch}", owner_id, owner_name
            )
        else:
            inv_id = int(existing_inv["inventory_id"])
            old_qty = int(existing_inv["quantity"])
            conn.execute(
                """
                UPDATE Inventory
                SET expiry_date = ?, quantity = ?, purchase_price = ?, price = ?, min_stock_level = ?, is_demo_data = 0,
                    updated_at = datetime('now', 'localtime')
                WHERE inventory_id = ?
                """,
                (expiry_date.strip(), int(quantity), eff_buy_price, float(price), int(min_stock_level), inv_id),
            )
            action_type = "Inventory Updates"
            action_desc = f"Updated batch {clean_batch} of {clean_name} {clean_strength} {clean_form} (Qty {int(quantity)}) at {ph['name']}."
            if int(quantity) != old_qty:
                _record_stock_history_conn(
                    conn, pharmacy_id, inv_id, med_id, "Batch Restock/Update", old_qty, int(quantity), f"Batch {clean_batch}", owner_id, owner_name
                )

    log_activity(
        actor_id=owner_id,
        actor_role="pharmacy_owner",
        actor_name=owner_name,
        pharmacy_id=pharmacy_id,
        activity_type=action_type,
        description=action_desc,
        db_path=db_path,
    )
    return True, action_desc, inv_id


def update_inventory_row(
    owner_id: int,
    owner_name: str,
    inventory_id: int,
    quantity: int,
    price: float,
    min_stock_level: int,
    expiry_date: str,
    purchase_price: Optional[float] = None,
    category: Optional[str] = None,
    manufacturer: Optional[str] = None,
    description: Optional[str] = None,
    batch_number: Optional[str] = None,
    image_bytes: Optional[bytes] = None,
    image_filename: str = "",
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, str]:
    """Update medicine metadata, prices, quantity, batch, min stock, expiry, and image."""
    row = fetch_one(
        """
        SELECT i.*, p.owner_id, p.name AS pharmacy_name,
               m.name AS medicine_name, m.strength, m.dosage_form, m.category AS cur_cat,
               m.manufacturer AS cur_mfg, m.description AS cur_desc
        FROM Inventory i
        INNER JOIN Pharmacies p ON p.pharmacy_id = i.pharmacy_id
        INNER JOIN Medicines m ON m.medicine_id = i.medicine_id
        WHERE i.inventory_id = ?
        """,
        (inventory_id,),
        db_path=db_path,
    )
    if row is None or row["owner_id"] != owner_id:
        return False, "Unauthorized or inventory record not found."

    ok, msg = validate_inventory_fields(
        row["medicine_name"], row["strength"], row["dosage_form"], expiry_date, quantity, price, min_stock_level
    )
    if not ok:
        return False, msg

    eff_buy = float(row.get("purchase_price") or 0.0)
    if purchase_price is not None:
        if float(purchase_price) < 0:
            return False, "Purchase price cannot be negative."
        eff_buy = float(purchase_price)

    new_batch = (batch_number if batch_number is not None else row["batch_number"]).strip() or row["batch_number"]
    old_qty = int(row["quantity"])

    with transaction(db_path) as conn:
        conn.execute(
            """
            UPDATE Inventory
            SET batch_number = ?, quantity = ?, purchase_price = ?, price = ?, min_stock_level = ?, expiry_date = ?,
                is_demo_data = 0, updated_at = datetime('now', 'localtime')
            WHERE inventory_id = ?
            """,
            (new_batch, int(quantity), eff_buy, float(price), int(min_stock_level), expiry_date.strip(), inventory_id),
        )
        conn.execute(
            """
            UPDATE Medicines
            SET category = ?, manufacturer = ?, description = ?
            WHERE medicine_id = ?
            """,
            (
                (category if category is not None else row["cur_cat"]).strip() or "General",
                (manufacturer if manufacturer is not None else row["cur_mfg"]).strip(),
                (description if description is not None else row["cur_desc"]).strip(),
                row["medicine_id"],
            ),
        )
        if image_bytes:
            saved_img = _save_medicine_image(image_bytes, int(row["medicine_id"]), image_filename)
            if saved_img:
                conn.execute("UPDATE Medicines SET image_path = ? WHERE medicine_id = ?", (saved_img, row["medicine_id"]))

        if int(quantity) != old_qty:
            _record_stock_history_conn(
                conn,
                int(row["pharmacy_id"]),
                int(inventory_id),
                int(row["medicine_id"]),
                "Manual Stock Update",
                old_qty,
                int(quantity),
                f"Batch {new_batch}",
                owner_id,
                owner_name,
            )

    log_activity(
        actor_id=owner_id,
        actor_role="pharmacy_owner",
        actor_name=owner_name,
        pharmacy_id=row["pharmacy_id"],
        activity_type="Inventory Updates",
        description=(
            f"Updated {row['medicine_name']} {row['strength']} at {row['pharmacy_name']}: "
            f"Qty={int(quantity)}, Price={format_inr(float(price))}, MinStock={int(min_stock_level)}."
        ),
        db_path=db_path,
    )
    return True, "Medicine & inventory details updated cleanly (selling price reflects immediately in future sales)."


def delete_inventory_row(
    owner_id: int,
    owner_name: str,
    inventory_id: int,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, str]:
    """Delete an inventory record belonging to the owner's pharmacy and audit in Stock_History."""
    row = fetch_one(
        """
        SELECT i.inventory_id, i.pharmacy_id, i.medicine_id, i.quantity, i.batch_number,
               p.owner_id, p.name AS pharmacy_name, m.name AS medicine_name, m.strength
        FROM Inventory i
        INNER JOIN Pharmacies p ON p.pharmacy_id = i.pharmacy_id
        INNER JOIN Medicines m ON m.medicine_id = i.medicine_id
        WHERE i.inventory_id = ?
        """,
        (inventory_id,),
        db_path=db_path,
    )
    if row is None or row["owner_id"] != owner_id:
        return False, "Unauthorized or inventory item not found."

    with transaction(db_path) as conn:
        _record_stock_history_conn(
            conn,
            int(row["pharmacy_id"]),
            None,
            int(row["medicine_id"]),
            "Batch Deleted",
            int(row["quantity"]),
            0,
            f"Deleted batch {row['batch_number']}",
            owner_id,
            owner_name,
        )
        conn.execute("DELETE FROM Inventory WHERE inventory_id = ?", (inventory_id,))

    log_activity(
        actor_id=owner_id,
        actor_role="pharmacy_owner",
        actor_name=owner_name,
        pharmacy_id=row["pharmacy_id"],
        activity_type="Medicine Deletion",
        description=f"Deleted {row['medicine_name']} {row['strength']} from {row['pharmacy_name']} inventory.",
        db_path=db_path,
    )
    return True, "Medicine removed from inventory."


def create_supplier(
    owner_id: int,
    pharmacy_id: int,
    name: str,
    contact_person: str,
    phone: str,
    email: str = "",
    address: str = "",
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, str, Optional[int]]:
    """Create a pharmacy supplier record for purchase restocking."""
    ph = fetch_one("SELECT pharmacy_id FROM Pharmacies WHERE pharmacy_id = ? AND owner_id = ?", (pharmacy_id, owner_id), db_path=db_path)
    if ph is None:
        return False, "Unauthorized pharmacy selection.", None
    ok_n, clean_name = validate_name(name, "Supplier name")
    if not ok_n:
        return False, clean_name, None
    with transaction(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO Suppliers (pharmacy_id, name, contact_person, phone, email, address, is_demo_data)
            VALUES (?, ?, ?, ?, ?, ?, 0)
            """,
            (pharmacy_id, clean_name, (contact_person or "").strip(), (phone or "").strip(), (email or "").strip(), (address or "").strip()),
        )
        sup_id = int(cur.lastrowid)
    return True, f"Supplier '{clean_name}' added.", sup_id


def get_pharmacy_suppliers(pharmacy_id: int, db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    """List suppliers configured for a pharmacy."""
    return fetch_all("SELECT * FROM Suppliers WHERE pharmacy_id = ? ORDER BY name ASC", (pharmacy_id,), db_path=db_path)


def record_purchase_restock(
    owner_id: int,
    owner_name: str,
    pharmacy_id: int,
    inventory_id: int,
    supplier_id: Optional[int],
    added_qty: int,
    unit_cost: float,
    new_expiry: Optional[str] = None,
    notes: str = "",
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, str, Optional[int]]:
    """Create a Purchase Order, increment Inventory stock atomically, and log Stock_History."""
    try:
        qty = int(added_qty)
        cost = float(unit_cost)
    except (TypeError, ValueError):
        return False, "Quantity and unit cost must be valid numbers.", None
    if qty <= 0:
        return False, "Purchased quantity must be at least 1.", None
    if cost < 0:
        return False, "Unit purchase cost cannot be negative.", None

    inv = fetch_one(
        """
        SELECT i.*, p.owner_id, p.name AS pharmacy_name, m.name AS medicine_name, m.strength
        FROM Inventory i
        INNER JOIN Pharmacies p ON p.pharmacy_id = i.pharmacy_id
        INNER JOIN Medicines m ON m.medicine_id = i.medicine_id
        WHERE i.inventory_id = ? AND i.pharmacy_id = ?
        """,
        (inventory_id, pharmacy_id),
        db_path=db_path,
    )
    if inv is None or inv["owner_id"] != owner_id:
        return False, "Unauthorized or medicine batch not found.", None

    eff_exp = inv["expiry_date"]
    if new_expiry and new_expiry.strip():
        ok_exp, exp_res = validate_expiry_date(new_expiry)
        if not ok_exp:
            return False, exp_res, None
        eff_exp = exp_res

    old_qty = int(inv["quantity"])
    new_qty = old_qty + qty
    total_cost = round(qty * cost, 2)

    with transaction(db_path) as conn:
        conn.execute(
            """
            UPDATE Inventory
            SET quantity = ?, purchase_price = ?, expiry_date = ?, is_demo_data = 0, updated_at = datetime('now', 'localtime')
            WHERE inventory_id = ?
            """,
            (new_qty, cost, eff_exp, inventory_id),
        )
        cur = conn.execute(
            """
            INSERT INTO Purchase_Orders (
                pharmacy_id, supplier_id, inventory_id, medicine_id, batch_number,
                expiry_date, ordered_qty, unit_cost, total_cost, status, notes, created_by, received_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'Received', ?, ?, datetime('now', 'localtime'))
            """,
            (
                pharmacy_id,
                supplier_id,
                inventory_id,
                inv["medicine_id"],
                inv["batch_number"],
                eff_exp,
                qty,
                cost,
                total_cost,
                (notes or "").strip(),
                owner_id,
            ),
        )
        po_id = int(cur.lastrowid)
        _record_stock_history_conn(
            conn,
            pharmacy_id,
            inventory_id,
            int(inv["medicine_id"]),
            "Purchase Restock",
            old_qty,
            new_qty,
            f"PO #{po_id} ({inv['batch_number']})",
            owner_id,
            owner_name,
        )

    log_activity(
        actor_id=owner_id,
        actor_role="pharmacy_owner",
        actor_name=owner_name,
        pharmacy_id=pharmacy_id,
        activity_type="Purchase Restock",
        description=f"PO #{po_id}: received +{qty} units of {inv['medicine_name']} {inv['strength']} (New stock: {new_qty}).",
        db_path=db_path,
    )
    return True, f"Purchase Order #{po_id} recorded! Stock increased from {old_qty} to {new_qty}.", po_id


def get_pharmacy_stock_history(pharmacy_id: int, db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    """Fetch chronological Stock_History entries for a pharmacy."""
    return fetch_all(
        """
        SELECT sh.*, m.name AS medicine_name, m.strength, m.dosage_form
        FROM Stock_History sh
        INNER JOIN Medicines m ON m.medicine_id = sh.medicine_id
        WHERE sh.pharmacy_id = ?
        ORDER BY sh.history_id DESC
        LIMIT 200
        """,
        (pharmacy_id,),
        db_path=db_path,
    )


def get_pharmacy_purchase_orders(pharmacy_id: int, db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    """Fetch Purchase_Orders joined with medicine & supplier metadata."""
    return fetch_all(
        """
        SELECT po.*, m.name AS medicine_name, m.strength, COALESCE(s.name, 'Direct Purchase') AS supplier_name
        FROM Purchase_Orders po
        INNER JOIN Medicines m ON m.medicine_id = po.medicine_id
        LEFT JOIN Suppliers s ON s.supplier_id = po.supplier_id
        WHERE po.pharmacy_id = ?
        ORDER BY po.po_id DESC
        LIMIT 100
        """,
        (pharmacy_id,),
        db_path=db_path,
    )


def import_inventory_dataframe(
    owner_id: int,
    owner_name: str,
    pharmacy_id: int,
    df: pd.DataFrame,
    db_path: Optional[str | Path] = None,
) -> Tuple[int, list[str]]:
    """Validate and import rows from a CSV or Excel DataFrame into inventory."""
    normalized_cols = {c: str(c).strip().lower().replace(" ", "_") for c in df.columns}
    df = df.rename(columns=normalized_cols)

    missing = REQUIRED_IMPORT_COLUMNS - set(df.columns)
    if missing:
        return 0, [f"Missing required column(s): {', '.join(sorted(missing))}"]

    imported_count = 0
    errors: list[str] = []

    for idx, row in df.iterrows():
        row_num = int(idx) + 2
        try:
            med_name = str(row.get("medicine_name", "") or "").strip()
            strength = str(row.get("strength", "") or "").strip()
            dosage_form = str(row.get("dosage_form", "") or "").strip()
            manufacturer = str(row.get("manufacturer", "") or "").strip()
            batch = str(row.get("batch_number", "IMP-BATCH") or "IMP-BATCH").strip()
            exp_raw = row.get("expiry_date", "")
            expiry = exp_raw.strftime("%Y-%m-%d") if hasattr(exp_raw, "strftime") else str(exp_raw or "").strip()[:10]
            qty = int(float(row.get("quantity", -1)))
            price = float(row.get("price", -1))
            buy_p = float(row.get("purchase_price", 0) if pd.notna(row.get("purchase_price")) else 0.0)
            min_stock = int(float(row.get("min_stock_level", 10) if pd.notna(row.get("min_stock_level")) else 10))
            kannada_name = str(row.get("kannada_name", "") or "").strip()
            category = str(row.get("category", "General") or "General").strip()
            desc = str(row.get("description", "") or "").strip()

            ok, msg, _ = add_or_update_inventory_item(
                owner_id=owner_id,
                owner_name=owner_name,
                pharmacy_id=pharmacy_id,
                medicine_name=med_name,
                strength=strength,
                dosage_form=dosage_form,
                manufacturer=manufacturer,
                batch_number=batch,
                expiry_date=expiry,
                quantity=qty,
                price=price,
                min_stock_level=min_stock,
                kannada_name=kannada_name,
                category=category,
                purchase_price=buy_p,
                description=desc,
                db_path=db_path,
            )
            if ok:
                imported_count += 1
            else:
                errors.append(f"Row {row_num}: {msg}")
        except Exception as exc:
            errors.append(f"Row {row_num}: invalid data ({exc})")

    return imported_count, errors


def get_pharmacy_inventory(pharmacy_id: int, db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    """Fetch complete inventory with medicine metadata for a pharmacy."""
    return fetch_all(
        """
        SELECT
            i.*,
            m.name AS medicine_name,
            m.kannada_name,
            m.strength,
            m.dosage_form,
            m.manufacturer,
            m.category,
            m.description,
            m.image_path
        FROM Inventory i
        INNER JOIN Medicines m ON m.medicine_id = i.medicine_id
        WHERE i.pharmacy_id = ?
        ORDER BY m.name ASC, m.strength ASC
        """,
        (pharmacy_id,),
        db_path=db_path,
    )


def _is_near_expiry(expiry_str: str, days: int = 30) -> bool:
    try:
        exp_dt = date.fromisoformat((expiry_str or "").strip()[:10])
        today = date.today()
        return today <= exp_dt <= (today + timedelta(days=days))
    except ValueError:
        return False


def render_add_medicine(user: dict[str, Any]) -> None:
    """Render full Medicine Management workspace (Add Medicine + Edit/Price/Qty/Image + Delete)."""
    render_section_header(
        "💊 Medicine Management",
        "Add new medicines with images, purchase/selling prices & descriptions, or edit existing stock, prices, and batches.",
    )
    pharmacy = render_pharmacy_selector(user["user_id"])
    if pharmacy is None:
        st.warning("Register a pharmacy under 'Pharmacy Profile' first before adding medicines.")
        return

    st.caption(f"Store: **{pharmacy['name']}** · Approval: **{pharmacy['status']}**")
    tab_add, tab_manage = st.tabs(["➕ Add New Medicine", "✏️ Edit Prices, Quantities, Details & Delete"])

    with tab_add:
        with st.form("add_medicine_form"):
            c1, c2, c3 = st.columns(3)
            with c1:
                med_name = st.text_input("Medicine Name *", placeholder="e.g., Paracetamol")
                strength = st.text_input("Strength *", placeholder="e.g., 500 mg or 650 mg")
                dosage_form = st.selectbox("Dosage Form *", options=["Tablet", "Capsule", "Syrup", "Powder", "Inhaler", "Drops", "Injection", "Ointment"])
                category = st.text_input("Category *", value="General")
            with c2:
                manufacturer = st.text_input("Manufacturer", placeholder="e.g., Micro Labs")
                batch_number = st.text_input("Batch Number *", value="BATCH-001")
                expiry_date = st.text_input("Expiry Date (YYYY-MM-DD) *", value="2027-12-31")
                kannada_name = st.text_input("Kannada Name (Optional)", placeholder="e.g., ಪ್ಯಾರಸಿಟಮಾಲ್")
            with c3:
                purchase_price = st.number_input("Purchase Price (₹)", min_value=0.0, value=18.0, step=0.5)
                price = st.number_input("Selling Price (₹) *", min_value=0.0, value=25.0, step=0.5)
                quantity = st.number_input("Quantity *", min_value=0, value=50, step=1)
                min_stock = st.number_input("Minimum Stock Level *", min_value=0, value=15, step=1)

            description = st.text_area("Description / Formulation Notes", placeholder="Enter therapeutic use, pack size, or storage guidance...")
            d_img, d_rx = st.columns([2, 1], vertical_alignment="center")
            with d_img:
                med_img = st.file_uploader("Upload Medicine Image (Optional)", type=["png", "jpg", "jpeg", "webp"], key="add_med_img")
            with d_rx:
                rx_req = st.checkbox("Requires Prescription (Rx)")

            if st.form_submit_button("💾 Save Medicine to Database", type="primary", width="stretch"):
                ok, msg, _ = add_or_update_inventory_item(
                    owner_id=user["user_id"],
                    owner_name=user["full_name"],
                    pharmacy_id=pharmacy["pharmacy_id"],
                    medicine_name=med_name,
                    strength=strength,
                    dosage_form=dosage_form,
                    manufacturer=manufacturer,
                    batch_number=batch_number,
                    expiry_date=expiry_date,
                    quantity=int(quantity),
                    price=float(price),
                    min_stock_level=int(min_stock),
                    kannada_name=kannada_name,
                    category=category,
                    requires_prescription=rx_req,
                    purchase_price=float(purchase_price),
                    description=description,
                    image_bytes=med_img.getvalue() if med_img else None,
                    image_filename=med_img.name if med_img else "",
                )
                if ok:
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)

    with tab_manage:
        items = get_pharmacy_inventory(pharmacy["pharmacy_id"])
        if not items:
            st.info("No medicines added yet. Use the 'Add New Medicine' tab.")
            return

        item_map = {r["inventory_id"]: r for r in items}
        sel_id = st.selectbox(
            "Select Medicine Batch to Edit or Delete",
            options=list(item_map.keys()),
            format_func=lambda iid: (
                f"{item_map[iid]['medicine_name']} ({item_map[iid]['strength']} · {item_map[iid]['dosage_form']}) "
                f"[Batch {item_map[iid]['batch_number']} · Qty {item_map[iid]['quantity']} · {format_inr(item_map[iid]['price'])}]"
            ),
            key="med_mgr_edit_sel",
        )
        sel = item_map[sel_id]

        if sel.get("image_path") and (BASE_DIR / sel["image_path"]).is_file():
            st.image(str(BASE_DIR / sel["image_path"]), caption=f"{sel['medicine_name']} Package Photo", width=180)

        with st.form("med_mgr_edit_form"):
            m1, m2, m3 = st.columns(3)
            with m1:
                ed_cat = st.text_input("Category", value=sel.get("category") or "General")
                ed_mfg = st.text_input("Manufacturer", value=sel.get("manufacturer") or "")
                ed_batch = st.text_input("Batch Number", value=sel["batch_number"])
            with m2:
                ed_buy = st.number_input("Purchase Price (₹)", min_value=0.0, value=float(sel.get("purchase_price") or 0.0), step=0.5)
                ed_sell = st.number_input("Selling Price (₹)", min_value=0.0, value=float(sel["price"]), step=0.5)
                ed_exp = st.text_input("Expiry Date (YYYY-MM-DD)", value=sel["expiry_date"])
            with m3:
                ed_qty = st.number_input("Quantity", min_value=0, value=int(sel["quantity"]), step=1)
                ed_min = st.number_input("Minimum Stock", min_value=0, value=int(sel["min_stock_level"]), step=1)
                ed_img = st.file_uploader("Replace Medicine Image (Optional)", type=["png", "jpg", "jpeg", "webp"], key="ed_med_img")

            ed_desc = st.text_area("Description", value=sel.get("description") or "")
            if st.form_submit_button("💾 Save Changes to Database", type="primary", width="stretch"):
                ok, msg = update_inventory_row(
                    owner_id=user["user_id"],
                    owner_name=user["full_name"],
                    inventory_id=sel["inventory_id"],
                    quantity=int(ed_qty),
                    price=float(ed_sell),
                    min_stock_level=int(ed_min),
                    expiry_date=ed_exp,
                    purchase_price=float(ed_buy),
                    category=ed_cat,
                    manufacturer=ed_mfg,
                    description=ed_desc,
                    batch_number=ed_batch,
                    image_bytes=ed_img.getvalue() if ed_img else None,
                    image_filename=ed_img.name if ed_img else "",
                )
                if ok:
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)

        confirm_del = st.checkbox("Confirm permanent deletion of this medicine batch", key=f"med_mgr_del_chk_{sel['inventory_id']}")
        if st.button("🗑️ Delete Medicine Batch", type="secondary", disabled=not confirm_del, key="med_mgr_del_btn"):
            ok_d, msg_d = delete_inventory_row(user["user_id"], user["full_name"], sel["inventory_id"])
            if ok_d:
                st.success(msg_d)
                st.rerun()
            else:
                st.error(msg_d)


def render_inventory_management(user: dict[str, Any]) -> None:
    """Render full Inventory Management with Search/Filter/Sort, Stock History, PO Restock, CSV/Excel Import & Reports."""
    render_section_header(
        "📦 Inventory Management & Stock Control",
        "Search, filter, and track stock levels, expired/near-expiry batches, stock movement history, and purchase restocks.",
    )
    pharmacy = render_pharmacy_selector(user["user_id"])
    if pharmacy is None:
        st.warning("Register a pharmacy under 'Pharmacy Profile' first before managing inventory.")
        return

    items = get_pharmacy_inventory(pharmacy["pharmacy_id"])
    out_of_stock = [r for r in items if int(r["quantity"]) == 0]
    low_stock = [r for r in items if 0 < int(r["quantity"]) <= int(r["min_stock_level"])]
    expired_items = [r for r in items if is_expired(r["expiry_date"])]
    near_exp_items = [r for r in items if _is_near_expiry(r["expiry_date"], days=30)]

    render_kpi_cards(
        [
            {"label": "Total Batches", "value": len(items), "tone": "blue"},
            {"label": "Low Stock", "value": len(low_stock), "tone": "amber"},
            {"label": "Out of Stock", "value": len(out_of_stock), "tone": "red"},
            {"label": "Expired / Near-Expiry", "value": f"{len(expired_items)} / {len(near_exp_items)}", "tone": "amber"},
        ],
        columns_per_row=4,
    )

    tab_view, tab_hist, tab_import = st.tabs(["Stock Table, Filter & Reports", "Stock History Ledger", "CSV / Excel Bulk Import"])

    with tab_view:
        if not items:
            st.info("No medicines in inventory yet.")
        else:
            f1, f2, f3 = st.columns([2, 1.3, 1.2])
            with f1:
                inv_q = st.text_input("Search Medicine / Batch / Category", placeholder="Type medicine name or batch...", key="inv_search_q")
            with f2:
                status_f = st.selectbox(
                    "Filter Status",
                    options=["All", "In Stock (>0)", "Low Stock", "Out of Stock (=0)", "Expired", "Near Expiry (<=30d)"],
                    key="inv_status_f",
                )
            with f3:
                sort_by = st.selectbox(
                    "Sort By",
                    options=["Name (A-Z)", "Quantity (Low-High)", "Selling Price (High-Low)", "Expiry Date (Soonest)"],
                    key="inv_sort_f",
                )

            filtered = items
            if inv_q.strip():
                ql = inv_q.strip().lower()
                filtered = [
                    r for r in filtered
                    if ql in r["medicine_name"].lower()
                    or ql in r["batch_number"].lower()
                    or ql in (r.get("category") or "").lower()
                ]
            if status_f == "In Stock (>0)":
                filtered = [r for r in filtered if int(r["quantity"]) > 0]
            elif status_f == "Low Stock":
                filtered = [r for r in filtered if 0 < int(r["quantity"]) <= int(r["min_stock_level"])]
            elif status_f == "Out of Stock (=0)":
                filtered = [r for r in filtered if int(r["quantity"]) == 0]
            elif status_f == "Expired":
                filtered = [r for r in filtered if is_expired(r["expiry_date"])]
            elif status_f == "Near Expiry (<=30d)":
                filtered = [r for r in filtered if _is_near_expiry(r["expiry_date"], days=30)]

            if sort_by == "Quantity (Low-High)":
                filtered.sort(key=lambda r: int(r["quantity"]))
            elif sort_by == "Selling Price (High-Low)":
                filtered.sort(key=lambda r: float(r["price"]), reverse=True)
            elif sort_by == "Expiry Date (Soonest)":
                filtered.sort(key=lambda r: r["expiry_date"])
            else:
                filtered.sort(key=lambda r: (r["medicine_name"].lower(), r["strength"]))

            df = pd.DataFrame([
                {
                    "ID": r["inventory_id"],
                    "Medicine": f"{r['medicine_name']} ({r['strength']} · {r['dosage_form']})",
                    "Category": r.get("category") or "General",
                    "Batch": r["batch_number"],
                    "Expiry": r["expiry_date"],
                    "Qty": int(r["quantity"]),
                    "Min": int(r["min_stock_level"]),
                    "Buy Price": format_inr(float(r.get("purchase_price") or 0.0)),
                    "Sell Price": format_inr(r["price"]),
                    "Status": (
                        "Expired" if is_expired(r["expiry_date"]) else
                        "Out of Stock" if int(r["quantity"]) == 0 else
                        "Low Stock" if int(r["quantity"]) <= int(r["min_stock_level"]) else
                        "Near Expiry" if _is_near_expiry(r["expiry_date"], 30) else
                        "Healthy"
                    ),
                    "Updated": format_timestamp_short(r["updated_at"]),
                }
                for r in filtered
            ])
            st.dataframe(df, width="stretch", hide_index=True)

            ex1, ex2 = st.columns(2)
            with ex1:
                st.download_button(
                    "📥 Export Inventory Report (CSV)",
                    data=dataframe_to_csv_bytes(df),
                    file_name=f"inventory_report_{pharmacy['pharmacy_id']}.csv",
                    mime="text/csv",
                    width="stretch",
                )
            with ex2:
                st.download_button(
                    "📊 Export Inventory Report (Excel)",
                    data=dataframe_to_excel_bytes(df, sheet_name="Inventory"),
                    file_name=f"inventory_report_{pharmacy['pharmacy_id']}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    width="stretch",
                )

    with tab_hist:
        hist_rows = get_pharmacy_stock_history(pharmacy["pharmacy_id"])
        if not hist_rows:
            st.info("No stock movements recorded yet. Stock changes from sales, restocks, edits, and reservations appear here.")
        else:
            hdf = pd.DataFrame([
                {
                    "Medicine": f"{h['medicine_name']} ({h['strength']})",
                    "Action": h["change_type"],
                    "Before": h["quantity_before"],
                    "Change": f"{h['quantity_change']:+d}",
                    "After": h["quantity_after"],
                    "Reference": h["reference_note"],
                    "Actor": h["actor_name"],
                    "Time": format_timestamp_short(h["created_at"]),
                }
                for h in hist_rows
            ])
            st.dataframe(hdf, width="stretch", hide_index=True)
            st.download_button(
                "📥 Download Stock History CSV",
                data=dataframe_to_csv_bytes(hdf),
                file_name=f"stock_history_{pharmacy['pharmacy_id']}.csv",
                mime="text/csv",
            )

    with tab_import:
        st.markdown("Import multiple medicines from `.csv` or `.xlsx` using Pandas & Openpyxl.")
        template_df = pd.DataFrame([
            {
                "medicine_name": "Metformin",
                "kannada_name": "ಮೆಟ್‌ಫಾರ್ಮಿನ್",
                "strength": "850 mg",
                "dosage_form": "Tablet",
                "manufacturer": "USV",
                "category": "Diabetes Care",
                "batch_number": "IMP-MET-01",
                "expiry_date": "2027-10-31",
                "quantity": 60,
                "purchase_price": 38.00,
                "price": 52.00,
                "min_stock_level": 15,
            }
        ])
        d1, d2 = st.columns(2)
        with d1:
            st.download_button(
                "Download Sample CSV Template",
                data=dataframe_to_csv_bytes(template_df),
                file_name="medifind_inventory_template.csv",
                mime="text/csv",
                width="stretch",
            )
        with d2:
            st.download_button(
                "Download Sample Excel Template",
                data=dataframe_to_excel_bytes(template_df, sheet_name="InventoryTemplate"),
                file_name="medifind_inventory_template.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                width="stretch",
            )

        uploaded_file = st.file_uploader("Upload CSV or Excel (.xlsx) Inventory File", type=["csv", "xlsx"])
        if uploaded_file is not None:
            try:
                upload_df = (
                    pd.read_csv(BytesIO(uploaded_file.getvalue()))
                    if uploaded_file.name.lower().endswith(".csv")
                    else pd.read_excel(BytesIO(uploaded_file.getvalue()), engine="openpyxl")
                )
                st.dataframe(upload_df.head(20), width="stretch", hide_index=True)
                if st.button("Validate & Import into Database", type="primary", width="stretch"):
                    imported, errs = import_inventory_dataframe(
                        owner_id=user["user_id"],
                        owner_name=user["full_name"],
                        pharmacy_id=pharmacy["pharmacy_id"],
                        df=upload_df,
                    )
                    if imported > 0:
                        st.success(f"Imported/updated {imported} inventory record(s) successfully!")
                    if errs:
                        st.error("Validation issues encountered:\n" + "\n".join(errs[:15]))
            except Exception as exc:
                st.error(f"Could not read uploaded file: {exc}")


def render_suppliers_and_purchases(user: dict[str, Any]) -> None:
    """Manage Pharmacy Suppliers and Purchase Orders to add stock cleanly."""
    render_section_header(
        "🚚 Suppliers & Purchase Orders",
        "Add wholesale medicine suppliers and receive purchased stock directly into Inventory with Stock History tracking.",
    )
    pharmacy = render_pharmacy_selector(user["user_id"])
    if pharmacy is None:
        st.warning("Register a pharmacy first.")
        return

    c_po, c_sup = st.columns([1.25, 1.0])
    items = get_pharmacy_inventory(pharmacy["pharmacy_id"])
    suppliers = get_pharmacy_suppliers(pharmacy["pharmacy_id"])

    with c_po:
        with st.container(border=True):
            st.markdown("#### 📥 Receive Purchased Stock (Purchase Order)")
            if not items:
                st.info("Add a medicine under Medicine Management first before creating a Purchase Order.")
            else:
                inv_map = {r["inventory_id"]: r for r in items}
                sup_opts = {0: "Direct Walk-In Wholesale"} | {s["supplier_id"]: s["name"] for s in suppliers}
                prefill_inv_id = st.session_state.pop("po_prefill_inv_id", None)
                inv_keys = list(inv_map.keys())
                def_idx = inv_keys.index(prefill_inv_id) if prefill_inv_id in inv_keys else 0
                prefill_qty = int(st.session_state.pop("po_prefill_qty", 30))

                with st.form("po_receive_form"):
                    sel_iid = st.selectbox(
                        "Medicine Batch",
                        options=inv_keys,
                        index=def_idx,
                        format_func=lambda iid: f"{inv_map[iid]['medicine_name']} ({inv_map[iid]['strength']}) · Batch {inv_map[iid]['batch_number']} [Now: {inv_map[iid]['quantity']}]",
                    )
                    sel_sup = st.selectbox("Supplier", options=list(sup_opts.keys()), format_func=lambda k: sup_opts[k])
                    p1, p2, p3 = st.columns(3)
                    with p1:
                        add_qty = st.number_input("Purchased Qty", min_value=1, value=max(1, prefill_qty), step=1)
                    with p2:
                        u_cost = st.number_input("Unit Cost (₹)", min_value=0.0, value=float(inv_map[sel_iid].get("purchase_price") or 15.0), step=0.5)
                    with p3:
                        new_exp = st.text_input("New Expiry (YYYY-MM-DD)", value=inv_map[sel_iid]["expiry_date"])
                    po_notes = st.text_input("Invoice / PO Notes", placeholder="e.g., Supplier Bill #SP-894")

                    if st.form_submit_button("✅ Receive Stock & Log PO", type="primary", width="stretch"):
                        ok, msg, _ = record_purchase_restock(
                            owner_id=user["user_id"],
                            owner_name=user["full_name"],
                            pharmacy_id=pharmacy["pharmacy_id"],
                            inventory_id=sel_iid,
                            supplier_id=sel_sup if sel_sup != 0 else None,
                            added_qty=int(add_qty),
                            unit_cost=float(u_cost),
                            new_expiry=new_exp,
                            notes=po_notes,
                        )
                        if ok:
                            st.success(msg)
                            st.rerun()
                        else:
                            st.error(msg)

    with c_sup:
        with st.container(border=True):
            st.markdown("#### 🏢 Add New Supplier")
            with st.form("add_supplier_form"):
                s_name = st.text_input("Supplier Name *", placeholder="e.g., Bengaluru Medico Wholesale")
                s_contact = st.text_input("Contact Person", placeholder="e.g., Ramesh Kumar")
                s_phone = st.text_input("Phone", placeholder="e.g., 08023456789")
                s_email = st.text_input("Email", placeholder="orders@supplier.com")
                s_addr = st.text_input("Address", placeholder="City wholesale market")
                if st.form_submit_button("➕ Save Supplier", type="secondary", width="stretch"):
                    ok, msg, _ = create_supplier(
                        user["user_id"], pharmacy["pharmacy_id"], s_name, s_contact, s_phone, s_email, s_addr
                    )
                    if ok:
                        st.success(msg)
                        st.rerun()
                    else:
                        st.error(msg)

    render_section_header("Purchase Order History")
    po_rows = get_pharmacy_purchase_orders(pharmacy["pharmacy_id"])
    if po_rows:
        po_df = pd.DataFrame([
            {
                "PO #": p["po_id"],
                "Supplier": p["supplier_name"],
                "Medicine": f"{p['medicine_name']} ({p['strength']})",
                "Batch": p["batch_number"],
                "Qty Added": p["ordered_qty"],
                "Unit Cost": format_inr(p["unit_cost"]),
                "Total Cost": format_inr(p["total_cost"]),
                "Expiry": p["expiry_date"],
                "Status": p["status"],
                "Received": format_timestamp_short(p["received_at"] or p["created_at"]),
            }
            for p in po_rows
        ])
        st.dataframe(po_df, width="stretch", hide_index=True)
    else:
        st.info("No purchase orders recorded yet.")


def render_low_stock_alerts(user: dict[str, Any]) -> None:
    """Render Low Stock, Out-of-Stock, Expired, and Near-Expiry Alerts for the active pharmacy."""
    render_section_header("⚠️ Low Stock, Out-of-Stock & Expiry Alerts", "Monitor shortages, out-of-stock SKUs, and expired/near-expiry batches.")
    pharmacy = render_pharmacy_selector(user["user_id"])
    if pharmacy is None:
        st.warning("Register a pharmacy first.")
        return

    items = get_pharmacy_inventory(pharmacy["pharmacy_id"])
    out_items = [r for r in items if int(r["quantity"]) == 0]
    low_items = [r for r in items if int(r["quantity"]) <= int(r["min_stock_level"])]
    exp_items = [r for r in items if is_expired(r["expiry_date"])]
    near_exp = [r for r in items if _is_near_expiry(r["expiry_date"], 30)]

    if not low_items and not out_items:
        st.success(f"All medicines at {pharmacy['name']} are currently above minimum stock thresholds!")
    else:
        st.warning(f"{len(low_items)} medicine(s) at or below minimum stock level ({len(out_items)} completely out of stock).")
        df = pd.DataFrame([
            {
                "Medicine": f"{r['medicine_name']} ({r['strength']} · {r['dosage_form']})",
                "Current Quantity": r["quantity"],
                "Minimum Stock": r["min_stock_level"],
                "Alert Status": "Out of Stock" if r["quantity"] == 0 else "Critical Low" if r["quantity"] <= r["min_stock_level"] * 0.5 else "Low Stock",
                "Last Updated": format_timestamp_short(r["updated_at"]),
            }
            for r in low_items
        ])
        st.dataframe(df, width="stretch", hide_index=True)

    if exp_items:
        st.error(f"Expired Inventory Alert: {len(exp_items)} batch(es) past expiry date!")
        exp_df = pd.DataFrame([
            {
                "Medicine": f"{r['medicine_name']} ({r['strength']})",
                "Batch": r["batch_number"],
                "Expiry Date": r["expiry_date"],
                "Recorded Qty": r["quantity"],
            }
            for r in exp_items
        ])
        st.dataframe(exp_df, width="stretch", hide_index=True)

    if near_exp:
        st.warning(f"Near-Expiry Alert (<= 30 days): {len(near_exp)} batch(es) expiring soon.")
        ne_df = pd.DataFrame([
            {
                "Medicine": f"{r['medicine_name']} ({r['strength']})",
                "Batch": r["batch_number"],
                "Expiry Date": r["expiry_date"],
                "Recorded Qty": r["quantity"],
            }
            for r in near_exp
        ])
        st.dataframe(ne_df, width="stretch", hide_index=True)
