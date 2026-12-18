"""Pharmacy Owner Medicine Management, Inventory CRUD, Suppliers, Purchase Orders, Stock History & Imports."""

from datetime import date, timedelta
from html import escape
from io import BytesIO
from pathlib import Path
import secrets
from typing import Any, Optional, Tuple

import pandas as pd
import streamlit as st

from aiml.stock_prediction import predict_medicine_stockout
from database.db import fetch_all, fetch_one, transaction
from database.sample_data import REAL_DEMO_MEDICINES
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


def _normalize_import_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize uploaded CSV/Excel headers (including Medicine Management exports) into canonical columns."""
    alias_map = {
        "medicine": "medicine_name",
        "name": "medicine_name",
        "medicine_name": "medicine_name",
        "price_per_pack_(₹)": "price",
        "price_per_pack": "price",
        "unit_price": "price",
        "selling_price": "price",
        "price": "price",
        "qty": "quantity",
        "stock": "quantity",
        "quantity": "quantity",
        "minimum_stock": "min_stock_level",
        "minimum_stock_level": "min_stock_level",
        "min_stock": "min_stock_level",
        "min_stock_level": "min_stock_level",
        "form": "dosage_form",
        "dosage_form": "dosage_form",
        "strength": "strength",
    }
    renamed: dict[Any, str] = {}
    for col in df.columns:
        slug = str(col).strip().lower().replace(" ", "_")
        renamed[col] = alias_map.get(slug, slug)
    out = df.rename(columns=renamed).copy()

    # Handle combined 'Strength & Form' column if re-importing an exported sheet
    if "strength_&_form" in out.columns and ("strength" not in out.columns or "dosage_form" not in out.columns):
        split_vals = out["strength_&_form"].astype(str).str.split("·", n=1, expand=True)
        if "strength" not in out.columns:
            out["strength"] = split_vals[0].fillna("Standard").str.strip()
        if "dosage_form" not in out.columns and split_vals.shape[1] > 1:
            out["dosage_form"] = split_vals[1].fillna("Tablet").str.strip()

    if "strength" not in out.columns:
        out["strength"] = "Standard"
    if "dosage_form" not in out.columns:
        out["dosage_form"] = "Tablet"
    return out


def _clean_numeric_cell(val: Any, default: Optional[float] = None) -> Optional[float]:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return default
    cleaned = str(val).replace("₹", "").replace(",", "").strip()
    if not cleaned:
        return default
    return float(cleaned)


def preview_medicine_import_calculations(
    pharmacy_id: int,
    df: pd.DataFrame,
    db_path: Optional[str | Path] = None,
) -> Tuple[list[dict[str, Any]], list[str], dict[str, Any]]:
    """Validate and calculate stock value, Low/Out status, and AI demand metrics for an uploaded medicine sheet."""
    norm_df = _normalize_import_dataframe(df)
    missing = REQUIRED_IMPORT_COLUMNS - set(norm_df.columns)
    if missing:
        return [], [f"Missing required column(s): {', '.join(sorted(missing))}"], {}

    existing_items = get_pharmacy_inventory(pharmacy_id, db_path=db_path)
    calc_rows: list[dict[str, Any]] = []
    errors: list[str] = []

    for idx, row in norm_df.iterrows():
        row_num = int(idx) + 2
        try:
            med_name = str(row.get("medicine_name", "") or "").strip()
            strength = str(row.get("strength", "Standard") or "Standard").strip() or "Standard"
            dosage_form = str(row.get("dosage_form", "Tablet") or "Tablet").strip() or "Tablet"
            manufacturer = str(row.get("manufacturer", "") or "").strip()
            raw_batch = row.get("batch_number")
            explicit_batch = str(raw_batch).strip() if raw_batch is not None and pd.notna(raw_batch) and str(raw_batch).strip() else ""

            exp_raw = row.get("expiry_date")
            default_expiry = (date.today() + timedelta(days=730)).strftime("%Y-%m-%d")
            if exp_raw is None or (isinstance(exp_raw, float) and pd.isna(exp_raw)) or not str(exp_raw).strip():
                expiry = default_expiry
            else:
                expiry = exp_raw.strftime("%Y-%m-%d") if hasattr(exp_raw, "strftime") else str(exp_raw).strip()[:10]

            qty_val = _clean_numeric_cell(row.get("quantity"), -1.0)
            price_val = _clean_numeric_cell(row.get("price"), -1.0)
            buy_p = _clean_numeric_cell(row.get("purchase_price"), 0.0) or 0.0
            min_stock_val = _clean_numeric_cell(row.get("min_stock_level"), 15.0)
            qty = int(qty_val if qty_val is not None else -1)
            price = float(price_val if price_val is not None else -1.0)
            min_stock = int(min_stock_val if min_stock_val is not None else 15)

            kannada_name = str(row.get("kannada_name", "") or "").strip()
            category = str(row.get("category", "General") or "General").strip()
            desc = str(row.get("description", "") or "").strip()

            ok_v, msg_v = validate_inventory_fields(med_name, strength, dosage_form, expiry, qty, price, min_stock)
            if not ok_v:
                errors.append(f"Row {row_num}: {msg_v}")
                continue

            matching_existing = next(
                (
                    r for r in existing_items
                    if r["medicine_name"].strip().lower() == med_name.lower()
                    and r["strength"].strip().lower() == strength.lower()
                    and r["dosage_form"].strip().lower() == dosage_form.lower()
                ),
                None,
            )
            target_batch = explicit_batch or (matching_existing["batch_number"] if matching_existing else "BATCH-001")
            eff_buy_p = round(buy_p if buy_p > 0 else price * 0.76, 2)
            stock_value = round(qty * price, 2)
            daily_est = max(1.0, min_stock * 0.15)
            days_left = 0.0 if qty == 0 else round(qty / daily_est, 1)
            rec_reorder = max(0, int(round((daily_est * 14 + min_stock) - qty)))
            calc_status = "Out of Stock" if qty == 0 else "Low Stock" if qty <= min_stock else "In Stock"

            calc_rows.append(
                {
                    "row_num": row_num,
                    "medicine_name": med_name,
                    "strength": strength,
                    "dosage_form": dosage_form,
                    "manufacturer": manufacturer,
                    "batch_number": target_batch,
                    "expiry_date": expiry,
                    "quantity": qty,
                    "price": price,
                    "purchase_price": eff_buy_p,
                    "min_stock_level": min_stock,
                    "kannada_name": kannada_name,
                    "category": category,
                    "description": desc,
                    "stock_value": stock_value,
                    "calc_status": calc_status,
                    "est_days_left": days_left,
                    "recommended_reorder": rec_reorder,
                }
            )
        except Exception as exc:
            errors.append(f"Row {row_num}: invalid data ({exc})")

    summary = {
        "row_count": len(calc_rows),
        "total_units": sum(int(r["quantity"]) for r in calc_rows),
        "total_value": round(sum(float(r["stock_value"]) for r in calc_rows), 2),
        "low_stock_count": sum(1 for r in calc_rows if r["calc_status"] == "Low Stock"),
        "out_of_stock_count": sum(1 for r in calc_rows if r["calc_status"] == "Out of Stock"),
    }
    return calc_rows, errors, summary


def calculate_and_import_medicine_list(
    owner_id: int,
    owner_name: str,
    pharmacy_id: int,
    df: pd.DataFrame,
    db_path: Optional[str | Path] = None,
) -> Tuple[int, list[str], list[dict[str, Any]], dict[str, Any]]:
    """Calculate stock metrics for uploaded medicines and save each row into Medicine Management (is_demo_data = 0)."""
    calc_rows, errors, summary = preview_medicine_import_calculations(pharmacy_id, df, db_path=db_path)
    if not calc_rows:
        return 0, errors, [], summary

    imported_count = 0
    saved_ids: list[int] = []
    saved_rows: list[dict[str, Any]] = []

    for r in calc_rows:
        ok, msg, inv_id = add_or_update_inventory_item(
            owner_id=owner_id,
            owner_name=owner_name,
            pharmacy_id=pharmacy_id,
            medicine_name=r["medicine_name"],
            strength=r["strength"],
            dosage_form=r["dosage_form"],
            manufacturer=r["manufacturer"],
            batch_number=r["batch_number"],
            expiry_date=r["expiry_date"],
            quantity=r["quantity"],
            price=r["price"],
            min_stock_level=r["min_stock_level"],
            kannada_name=r["kannada_name"],
            category=r["category"],
            purchase_price=r["purchase_price"],
            description=r["description"],
            db_path=db_path,
        )
        if ok:
            imported_count += 1
            if inv_id is not None:
                saved_ids.append(int(inv_id))
            saved_rows.append(r)
        else:
            errors.append(f"Row {r['row_num']}: {msg}")

    summary["imported_count"] = imported_count
    summary["saved_ids"] = saved_ids
    return imported_count, errors, saved_rows, summary


def import_inventory_dataframe(
    owner_id: int,
    owner_name: str,
    pharmacy_id: int,
    df: pd.DataFrame,
    db_path: Optional[str | Path] = None,
) -> Tuple[int, list[str]]:
    """Validate, calculate, and import rows from a CSV or Excel DataFrame into inventory & Medicine Management."""
    imported_count, errors, _, _ = calculate_and_import_medicine_list(
        owner_id=owner_id,
        owner_name=owner_name,
        pharmacy_id=pharmacy_id,
        df=df,
        db_path=db_path,
    )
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


def get_saved_pharmacy_medicines(pharmacy_id: int, db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    """Fetch pharmacy-saved/updated medicines (is_demo_data = 0) newest first for Medicine Management."""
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
        WHERE i.pharmacy_id = ? AND COALESCE(i.is_demo_data, 0) = 0
        ORDER BY i.updated_at DESC, i.inventory_id DESC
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


def _sort_saved_first(saved_items: list[dict[str, Any]], recent_ids: list[int]) -> list[dict[str, Any]]:
    """Keep recently saved/edited rows from the active session ordered LIFO when timestamps share the same second."""
    if not recent_ids:
        return list(saved_items)
    pos_map = {int(iid): idx for idx, iid in enumerate(recent_ids)}
    return sorted(
        saved_items,
        key=lambda r: (
            str(r.get("updated_at") or ""),
            1 if int(r["inventory_id"]) in pos_map else 0,
            -pos_map.get(int(r["inventory_id"]), 10**6),
            int(r["inventory_id"]),
        ),
        reverse=True,
    )


def _build_medicine_table_df(items: list[dict[str, Any]]) -> pd.DataFrame:
    """Build standardized display DataFrame for Medicine Management tables."""
    rows = []
    for idx, r in enumerate(items, start=1):
        qty = int(r["quantity"])
        min_stk = int(r["min_stock_level"])
        status = "Out of Stock" if qty == 0 else "Low Stock" if qty <= min_stk else "In Stock"
        rows.append(
            {
                "#": idx,
                "Medicine Name": r["medicine_name"],
                "Strength & Form": f"{r['strength']} · {r['dosage_form']}",
                "Price per Pack (₹)": format_inr(r["price"]),
                "Quantity": qty,
                "Minimum Stock": min_stk,
                "Status": status,
                "Last Saved": format_timestamp_short(r["updated_at"]),
            }
        )
    return pd.DataFrame(rows)


def _render_saved_medicines_copy(
    pharmacy_id: int,
    pharmacy_name: str,
    saved_items: list[dict[str, Any]],
    all_items: list[dict[str, Any]],
    section_key: str,
) -> None:
    """Render identical live-synced Saved Medicines table copy in both Add and Edit sections."""
    st.divider()
    st.subheader(f"📋 Saved Medicines Table ({len(saved_items)})")
    st.caption(
        f"Every medicine saved for **{pharmacy_name}** is stored below and synced between Add New Medicine and Edit."
    )
    if saved_items:
        st.dataframe(
            _build_medicine_table_df(saved_items),
            width="stretch",
            hide_index=True,
            key=f"med_mgr_saved_df_{section_key}_{pharmacy_id}",
        )
    else:
        st.info(
            "No saved medicines yet. Select a medicine above and click **💾 Save Medicine to Database** — "
            "each saved medicine will appear here and stay stored in the Edit section too."
        )

    if all_items:
        with st.expander(f"📚 Full Store Inventory Catalog ({len(all_items)} medicines including Demo Stock)"):
            st.dataframe(
                _build_medicine_table_df(all_items),
                width="stretch",
                hide_index=True,
                key=f"med_mgr_all_df_{section_key}_{pharmacy_id}",
            )


def _record_recent_session_id(inv_id: Optional[int], remove: bool = False) -> None:
    """Track recently saved or edited inventory IDs in session state for deterministic display order."""
    if inv_id is None:
        return
    recent = [int(x) for x in st.session_state.get("med_mgr_recent_ids", []) if int(x) != int(inv_id)]
    if not remove:
        recent.insert(0, int(inv_id))
    st.session_state["med_mgr_recent_ids"] = recent


def render_add_medicine(user: dict[str, Any]) -> None:
    """Render Medicine Management workspace with Medicine Name, Price per Pack, Quantity, Minimum Stock Level & Delete."""
    render_section_header(
        "💊 Medicine Management",
        "Add or edit medicines with Medicine Name, Price per Pack (₹), Quantity, and Minimum Stock Level.",
    )
    pharmacy = render_pharmacy_selector(user["user_id"])
    if pharmacy is None:
        st.warning("Register a pharmacy under 'Pharmacy Profile' first before adding medicines.")
        return

    st.caption(f"Store: **{pharmacy['name']}** · Approval: **{pharmacy['status']}**")
    all_items = get_pharmacy_inventory(pharmacy["pharmacy_id"])
    recent_ids = st.session_state.get("med_mgr_recent_ids", [])
    saved_items = _sort_saved_first(get_saved_pharmacy_medicines(pharmacy["pharmacy_id"]), recent_ids)

    tab_add, tab_manage = st.tabs(["➕ Add New Medicine", "✏️ Edit Price, Quantity, Minimum Stock & Delete"])

    preset_map = {f"{m[0]} ({m[3]} · {m[4]}) — {format_inr(m[8])}/pack": m for m in REAL_DEMO_MEDICINES}
    preset_options = ["Custom Medicine (Enter Manually)"] + list(preset_map.keys())

    with tab_add:
        flash_add = st.session_state.pop("med_mgr_add_flash", None)
        if flash_add:
            kind, fmsg = flash_add
            if kind == "error":
                st.error(fmsg)
            elif kind == "warning":
                st.warning(fmsg)
            else:
                st.success(fmsg)

        chosen_preset_label = st.selectbox(
            "Quick-Select Real Medicine (28 Presets) or Choose Custom",
            options=preset_options,
            key=f"add_med_preset_sel_{pharmacy['pharmacy_id']}",
        )
        preset_slug = preset_options.index(chosen_preset_label)
        save_seq = int(st.session_state.get("med_mgr_save_seq", 0)) if preset_slug == 0 else 0
        preset = preset_map.get(chosen_preset_label)
        def_name = preset[0] if preset else ""
        def_strength = preset[3] if preset else "Standard"
        def_form = preset[4] if preset else "Tablet"
        def_mfg = preset[5] if preset else ""
        def_cat = preset[6] if preset else "General"
        def_rx = bool(preset[7]) if preset else False
        def_price = float(preset[8]) if preset else 25.0
        def_qty = int(preset[9]) if preset else 50
        def_min = int(preset[10]) if preset else 15
        def_kn = preset[1] if preset else ""

        with st.form(f"add_medicine_form_{pharmacy['pharmacy_id']}"):
            c1, c2, c3, c4 = st.columns([1.6, 1.0, 1.0, 1.1])
            with c1:
                med_name = st.text_input(
                    "1. Medicine Name *",
                    value=def_name,
                    placeholder="e.g., Dolo 650 or Paracetamol",
                    key=f"add_med_name_{pharmacy['pharmacy_id']}_{preset_slug}_{save_seq}",
                )
            with c2:
                price_per_pack = st.number_input(
                    "2. Price per Pack (₹) *",
                    min_value=0.0,
                    value=def_price,
                    step=1.0,
                    key=f"add_med_price_{pharmacy['pharmacy_id']}_{preset_slug}_{save_seq}",
                )
            with c3:
                quantity = st.number_input(
                    "3. Quantity *",
                    min_value=0,
                    value=def_qty,
                    step=1,
                    key=f"add_med_qty_{pharmacy['pharmacy_id']}_{preset_slug}_{save_seq}",
                )
            with c4:
                min_stock = st.number_input(
                    "4. Minimum Stock Level *",
                    min_value=0,
                    value=def_min,
                    step=1,
                    key=f"add_med_min_{pharmacy['pharmacy_id']}_{preset_slug}_{save_seq}",
                )

            if st.form_submit_button("💾 Save Medicine to Database", type="primary", width="stretch"):
                clean_med_name = (med_name or "").strip()
                matching_existing = next(
                    (
                        r for r in all_items
                        if r["medicine_name"].strip().lower() == clean_med_name.lower()
                        and r["strength"].strip().lower() == def_strength.strip().lower()
                        and r["dosage_form"].strip().lower() == def_form.strip().lower()
                    ),
                    None,
                )
                target_batch = matching_existing["batch_number"] if matching_existing else "BATCH-001"
                default_expiry = (
                    matching_existing["expiry_date"]
                    if matching_existing and matching_existing.get("expiry_date")
                    else (date.today() + timedelta(days=730)).strftime("%Y-%m-%d")
                )
                ok, msg, saved_inv_id = add_or_update_inventory_item(
                    owner_id=user["user_id"],
                    owner_name=user["full_name"],
                    pharmacy_id=pharmacy["pharmacy_id"],
                    medicine_name=clean_med_name,
                    strength=def_strength,
                    dosage_form=def_form,
                    manufacturer=def_mfg,
                    batch_number=target_batch,
                    expiry_date=default_expiry,
                    quantity=int(quantity),
                    price=float(price_per_pack),
                    min_stock_level=int(min_stock),
                    kannada_name=def_kn,
                    category=def_cat,
                    requires_prescription=def_rx,
                    purchase_price=round(float(price_per_pack) * 0.76, 2),
                )
                if ok:
                    _record_recent_session_id(saved_inv_id)
                    edit_ver_cur = int(st.session_state.get("med_mgr_edit_ver", 0)) + 1
                    st.session_state["med_mgr_edit_ver"] = edit_ver_cur
                    if saved_inv_id is not None:
                        st.session_state["med_mgr_last_inv_id"] = int(saved_inv_id)
                        st.session_state[f"med_mgr_edit_sel_{pharmacy['pharmacy_id']}_{edit_ver_cur}"] = int(saved_inv_id)
                    flash_kind = "error" if int(quantity) == 0 else "warning" if int(quantity) <= int(min_stock) else "success"
                    stock_note = (
                        " — ⚠️ OUT OF STOCK detected (flagged at top of Inventory Management)!"
                        if int(quantity) == 0
                        else " — ⚠️ LOW STOCK detected (flagged at top of Inventory Management)!"
                        if int(quantity) <= int(min_stock)
                        else "."
                    )
                    st.session_state["med_mgr_add_flash"] = (
                        flash_kind,
                        f"Saved {clean_med_name} ({def_strength} · {def_form}) — "
                        f"Price/Pack: {format_inr(float(price_per_pack))}, Qty: {int(quantity)}, Min Stock: {int(min_stock)}{stock_note}",
                    )
                    if preset_slug == 0:
                        st.session_state["med_mgr_save_seq"] = save_seq + 1
                    st.rerun()
                else:
                    st.error(msg)

        _render_saved_medicines_copy(
            pharmacy["pharmacy_id"],
            pharmacy["name"],
            saved_items,
            all_items,
            section_key="add",
        )

    with tab_manage:
        flash_edit = st.session_state.pop("med_mgr_edit_flash", None)
        if flash_edit:
            kind, fmsg = flash_edit
            if kind == "error":
                st.error(fmsg)
            elif kind == "warning":
                st.warning(fmsg)
            else:
                st.success(fmsg)

        saved_id_set = {int(r["inventory_id"]) for r in saved_items}
        ordered_items = saved_items + [r for r in all_items if int(r["inventory_id"]) not in saved_id_set]

        if not ordered_items:
            st.info("No medicines added yet. Use the 'Add New Medicine' tab.")
        else:
            item_map = {int(r["inventory_id"]): r for r in ordered_items}
            edit_ver = int(st.session_state.get("med_mgr_edit_ver", 0))
            edit_sel_key = f"med_mgr_edit_sel_{pharmacy['pharmacy_id']}_{edit_ver}"
            last_edit_id = st.session_state.get("med_mgr_last_inv_id")
            if edit_sel_key not in st.session_state or int(st.session_state[edit_sel_key]) not in item_map:
                st.session_state[edit_sel_key] = int(last_edit_id) if last_edit_id in item_map else int(ordered_items[0]["inventory_id"])

            sel_id = st.selectbox(
                "Select Medicine to Edit or Delete",
                options=list(item_map.keys()),
                format_func=lambda iid: (
                    f"{'★ Saved · ' if int(iid) in saved_id_set else ''}"
                    f"{item_map[iid]['medicine_name']} ({item_map[iid]['strength']}) "
                    f"[Price/Pack: {format_inr(item_map[iid]['price'])} · Qty: {item_map[iid]['quantity']} · Min Stock: {item_map[iid]['min_stock_level']}]"
                ),
                key=edit_sel_key,
            )
            sel = item_map[int(sel_id)]

            with st.form(f"med_mgr_edit_form_{pharmacy['pharmacy_id']}"):
                m1, m2, m3, m4 = st.columns([1.6, 1.0, 1.0, 1.1])
                with m1:
                    st.text_input(
                        "1. Medicine Name",
                        value=sel["medicine_name"],
                        disabled=True,
                        key=f"med_mgr_name_{sel['inventory_id']}",
                    )
                with m2:
                    ed_price = st.number_input(
                        "2. Price per Pack (₹)",
                        min_value=0.0,
                        value=float(sel["price"]),
                        step=1.0,
                        key=f"med_mgr_price_{sel['inventory_id']}",
                    )
                with m3:
                    ed_qty = st.number_input(
                        "3. Quantity",
                        min_value=0,
                        value=int(sel["quantity"]),
                        step=1,
                        key=f"med_mgr_qty_{sel['inventory_id']}",
                    )
                with m4:
                    ed_min = st.number_input(
                        "4. Minimum Stock Level",
                        min_value=0,
                        value=int(sel["min_stock_level"]),
                        step=1,
                        key=f"med_mgr_min_{sel['inventory_id']}",
                    )

                if st.form_submit_button("💾 Save Changes to Database", type="primary", width="stretch"):
                    ok, msg = update_inventory_row(
                        owner_id=user["user_id"],
                        owner_name=user["full_name"],
                        inventory_id=sel["inventory_id"],
                        quantity=int(ed_qty),
                        price=float(ed_price),
                        min_stock_level=int(ed_min),
                        expiry_date=sel["expiry_date"],
                    )
                    if ok:
                        _record_recent_session_id(sel["inventory_id"])
                        new_ver = edit_ver + 1
                        st.session_state["med_mgr_edit_ver"] = new_ver
                        st.session_state["med_mgr_last_inv_id"] = int(sel["inventory_id"])
                        st.session_state[f"med_mgr_edit_sel_{pharmacy['pharmacy_id']}_{new_ver}"] = int(sel["inventory_id"])
                        if int(ed_qty) == 0:
                            st.session_state["med_mgr_edit_flash"] = (
                                "error",
                                f"{msg} — 🚨 OUT OF STOCK detected (flagged at top of Inventory Management)!",
                            )
                        elif int(ed_qty) <= int(ed_min):
                            st.session_state["med_mgr_edit_flash"] = (
                                "warning",
                                f"{msg} — ⚠️ LOW STOCK detected (flagged at top of Inventory Management)!",
                            )
                        else:
                            st.session_state["med_mgr_edit_flash"] = ("success", msg)
                        st.rerun()
                    else:
                        st.error(msg)

            confirm_del = st.checkbox(
                "Confirm permanent deletion of this medicine record",
                key=f"med_mgr_del_chk_{sel['inventory_id']}",
            )
            if st.button(
                "🗑️ Delete Medicine",
                type="secondary",
                disabled=not confirm_del,
                key=f"med_mgr_del_btn_{pharmacy['pharmacy_id']}",
            ):
                ok_d, msg_d = delete_inventory_row(user["user_id"], user["full_name"], sel["inventory_id"])
                if ok_d:
                    _record_recent_session_id(sel["inventory_id"], remove=True)
                    st.session_state.pop(edit_sel_key, None)
                    st.session_state["med_mgr_edit_flash"] = ("success", msg_d)
                    st.rerun()
                else:
                    st.error(msg_d)

        _render_saved_medicines_copy(
            pharmacy["pharmacy_id"],
            pharmacy["name"],
            saved_items,
            all_items,
            section_key="edit",
        )


def adjust_inventory_quantity(
    owner_id: int,
    owner_name: str,
    inventory_id: int,
    delta: int,
    note: str = "",
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, str, Optional[int]]:
    """Increase or decrease an inventory item's stock safely (>= 0) with Stock_History and Activity_Logs audit."""
    row = fetch_one(
        """
        SELECT i.*, p.owner_id, p.name AS pharmacy_name,
               m.name AS medicine_name, m.strength, m.dosage_form
        FROM Inventory i
        INNER JOIN Pharmacies p ON p.pharmacy_id = i.pharmacy_id
        INNER JOIN Medicines m ON m.medicine_id = i.medicine_id
        WHERE i.inventory_id = ?
        """,
        (inventory_id,),
        db_path=db_path,
    )
    if row is None or row["owner_id"] != owner_id:
        return False, "Unauthorized or inventory record not found.", None

    old_qty = int(row["quantity"])
    new_qty = max(0, old_qty + int(delta))
    min_stk = int(row["min_stock_level"])
    change_type = "Stock Increase" if new_qty >= old_qty else "Stock Decrease"
    ref_note = note.strip() or f"Quick {change_type} ({new_qty - old_qty:+d})"

    with transaction(db_path) as conn:
        conn.execute(
            """
            UPDATE Inventory
            SET quantity = ?, is_demo_data = 0, updated_at = datetime('now', 'localtime')
            WHERE inventory_id = ?
            """,
            (new_qty, inventory_id),
        )
        _record_stock_history_conn(
            conn,
            int(row["pharmacy_id"]),
            int(inventory_id),
            int(row["medicine_id"]),
            change_type,
            old_qty,
            new_qty,
            ref_note,
            owner_id,
            owner_name,
        )

    status_tag = "Out of Stock" if new_qty == 0 else "Low Stock" if new_qty <= min_stk else "In Stock"
    msg = (
        f"{row['medicine_name']} ({row['strength']}): stock adjusted from {old_qty} to {new_qty} "
        f"(Min Stock: {min_stk} · Status: {status_tag})."
    )
    log_activity(
        actor_id=owner_id,
        actor_role="pharmacy_owner",
        actor_name=owner_name,
        pharmacy_id=int(row["pharmacy_id"]),
        activity_type="Inventory Updates",
        description=msg,
        db_path=db_path,
    )
    return True, msg, new_qty


def analyze_inventory_with_ml(
    pharmacy_id: int,
    items: list[dict[str, Any]],
    db_path: Optional[str | Path] = None,
) -> list[dict[str, Any]]:
    """Run AI/ML stock-out prediction over the given inventory list and classify Low Stock & Out-of-Stock priorities."""
    if not items:
        return []

    sales_all = fetch_all(
        """
        SELECT medicine_id, sale_date, quantity_sold
        FROM Sales
        WHERE pharmacy_id = ?
        ORDER BY sale_date ASC
        """,
        (pharmacy_id,),
        db_path=db_path,
    )
    sales_by_med: dict[int, list[dict[str, Any]]] = {}
    for s in sales_all:
        sales_by_med.setdefault(int(s["medicine_id"]), []).append(s)

    enriched: list[dict[str, Any]] = []
    for item in items:
        pred = predict_medicine_stockout(item, sales_by_med.get(int(item["medicine_id"]), []), horizon_days=14)
        qty = int(item["quantity"])
        min_stk = int(item["min_stock_level"])
        is_out = qty == 0
        is_threshold_low = 0 < qty <= min_stk
        is_ai_low = qty > min_stk and (pred["days_until_stockout"] <= 7 or pred["risk_level"] in ("Critical", "High"))

        if is_out:
            stock_status = "Out of Stock"
        elif is_threshold_low:
            stock_status = "Low Stock"
        elif is_ai_low:
            stock_status = "Low Stock (AI Alert)"
        else:
            stock_status = "In Stock"

        needs_alert = is_out or is_threshold_low or is_ai_low
        enriched.append(
            {
                **item,
                "qty": qty,
                "min_stock": min_stk,
                "stock_status": stock_status,
                "is_out_of_stock": is_out,
                "is_low_stock": is_threshold_low or is_ai_low,
                "needs_alert": needs_alert,
                "priority_tier": 0 if needs_alert else 1,
                "ai_risk_level": pred["risk_level"],
                "ai_days_left": pred["days_until_stockout"],
                "ai_avg_daily_sales": pred["avg_daily_sales"],
                "ai_predicted_7d": pred["predicted_7d_demand"],
                "ai_reorder_qty": pred["recommended_purchase_qty"],
                "ai_method": "Scikit-learn Ridge" if not pred["is_demo_estimate"] else "DEMO ESTIMATE (AI Baseline)",
                "ai_explanation": pred["explanation"],
            }
        )
    return enriched


def sort_enriched_inventory(rows: list[dict[str, Any]], sort_mode: str) -> list[dict[str, Any]]:
    """Sort inventory in Increasing or Decreasing order while keeping Low Stock & Out-of-Stock items at the top."""
    risk_rank = {"Critical": 0, "High": 1, "Moderate": 2, "Low": 3}
    if sort_mode.startswith("Decreasing"):
        return sorted(
            rows,
            key=lambda r: (r["priority_tier"], -int(r["qty"]), r["medicine_name"].lower(), r["strength"].lower()),
        )
    if sort_mode.startswith("AI / ML"):
        return sorted(
            rows,
            key=lambda r: (
                r["priority_tier"],
                risk_rank.get(r["ai_risk_level"], 9),
                float(r["ai_days_left"]),
                int(r["qty"]),
            ),
        )
    if sort_mode.startswith("Medicine Name"):
        return sorted(
            rows,
            key=lambda r: (r["priority_tier"], r["medicine_name"].lower(), r["strength"].lower()),
        )
    # Default: Increasing stock (Low -> High), with Low Stock & Out of Stock pinned on top
    return sorted(
        rows,
        key=lambda r: (r["priority_tier"], int(r["qty"]), r["medicine_name"].lower(), r["strength"].lower()),
    )


def _style_stock_control_df(df: pd.DataFrame):
    """Apply crisp high-contrast row styling based on Out of Stock and Low Stock status."""
    def _highlight_row(row: pd.Series) -> list[str]:
        status = str(row.get("Stock Status", ""))
        if status == "Out of Stock":
            style = "background-color: #FEE2E2; color: #991B1B; font-weight: 700;"
        elif status in ("Low Stock", "Low Stock (AI Alert)"):
            style = "background-color: #FEF3C7; color: #92400E; font-weight: 700;"
        else:
            style = "background-color: #F0FDF4; color: #065F46;"
        return [style] * len(row)

    return df.style.apply(_highlight_row, axis=1).format({"Est. Days Left": "{:.1f}"})


def render_inventory_management(user: dict[str, Any]) -> None:
    """Render Inventory Management & Stock Control with AI/ML Low Stock & Out-of-Stock Alerts (no Expiry Date)."""
    render_section_header(
        "📦 Inventory Management & Stock Control",
        "AI/ML monitoring of medicines stored in Medicine Management — Low Stock & Out-of-Stock stay pinned on top with live alerts.",
    )
    pharmacy = render_pharmacy_selector(user["user_id"])
    if pharmacy is None:
        st.warning("Register a pharmacy under 'Pharmacy Profile' first before managing inventory.")
        return

    all_items = get_pharmacy_inventory(pharmacy["pharmacy_id"])
    saved_items = get_saved_pharmacy_medicines(pharmacy["pharmacy_id"])

    src_saved_label = f"Medicine Management List ({len(saved_items)})"
    src_all_label = f"All Store Stock incl. Demo Catalog ({len(all_items)})"
    default_src_idx = 0 if saved_items else 1
    chosen_source = st.radio(
        "Medicine List Source",
        options=[src_saved_label, src_all_label],
        index=default_src_idx,
        horizontal=True,
        key=f"inv_src_mode_{pharmacy['pharmacy_id']}_{1 if saved_items else 0}",
    )
    source_items = saved_items if chosen_source == src_saved_label else all_items

    if not saved_items and chosen_source == src_all_label:
        st.caption(
            "Connected directly to Medicine Management — when you change any medicine quantity in Medicine Management, "
            "AI/ML detects Low Stock or Out-of-Stock items and moves them to the top with owner alerts."
        )
    else:
        st.caption(
            "Connected to Medicine Management — changing a medicine quantity in Medicine Management automatically updates "
            "AI/ML detection, owner alerts, and top-of-table priority here."
        )

    enriched = analyze_inventory_with_ml(pharmacy["pharmacy_id"], source_items)
    out_of_stock = [r for r in enriched if r["is_out_of_stock"]]
    low_stock = [r for r in enriched if r["is_low_stock"]]
    healthy_stock = [r for r in enriched if not r["needs_alert"]]

    render_kpi_cards(
        [
            {"label": "Tracked Medicines", "value": len(enriched), "tone": "blue"},
            {"label": "Low Stock (Rule + AI)", "value": len(low_stock), "tone": "amber"},
            {"label": "Out of Stock (= 0)", "value": len(out_of_stock), "tone": "red"},
            {"label": "In Stock (Healthy)", "value": len(healthy_stock), "tone": "green"},
        ],
        columns_per_row=4,
    )

    # Prominent Owner Shortage & AI Alerts
    if out_of_stock:
        out_names = ", ".join(f"{r['medicine_name']} ({r['strength']})" for r in out_of_stock[:6])
        more_out = f" +{len(out_of_stock) - 6} more" if len(out_of_stock) > 6 else ""
        st.error(
            f"🚨 OWNER OUT-OF-STOCK ALERT ({len(out_of_stock)}): {out_names}{more_out}. "
            f"Suggested AI Restock: {sum(int(r['ai_reorder_qty']) for r in out_of_stock)} pack(s)."
        )
    if low_stock:
        low_names = ", ".join(
            f"{r['medicine_name']} ({r['qty']}/{r['min_stock']} · {r['ai_days_left']}d)"
            for r in low_stock[:6]
        )
        more_low = f" +{len(low_stock) - 6} more" if len(low_stock) > 6 else ""
        st.warning(
            f"⚠️ OWNER LOW-STOCK AI/ML ALERT ({len(low_stock)}): {low_names}{more_low}. "
            f"Suggested AI Reorder Total: {sum(int(r['ai_reorder_qty']) for r in low_stock)} pack(s)."
        )
    if enriched and not out_of_stock and not low_stock:
        st.success(f"✅ All {len(enriched)} tracked medicine(s) at {pharmacy['name']} are above minimum thresholds & AI demand risk.")

    tab_view, tab_hist, tab_import = st.tabs(
        ["🤖 AI / ML Stock Control & Alerts", "📜 Stock History Ledger", "📥 CSV / Excel Bulk Import"]
    )

    with tab_view:
        if not enriched:
            st.info("No medicines in this list yet. Add or update medicines in **Medicine Management** or switch to All Store Stock.")
        else:
            f1, f2, f3 = st.columns([1.8, 1.35, 1.65])
            with f1:
                inv_q = st.text_input("Search Medicine / Category", placeholder="Type medicine name...", key="inv_search_q")
            with f2:
                status_f = st.selectbox(
                    "Filter Stock Status",
                    options=[
                        "All (Low & Out on Top)",
                        "Low Stock & Out of Stock",
                        "Low Stock Only",
                        "Out of Stock (=0)",
                        "AI / ML High Risk",
                        "In Stock (>0)",
                    ],
                    key="inv_status_f",
                )
            with f3:
                sort_by = st.selectbox(
                    "Sort Order (Low Stock Always Comes Up First)",
                    options=[
                        "Increasing Stock (Low → High, Low Stock on Top)",
                        "Decreasing Stock (High → Low, Low Stock on Top)",
                        "AI / ML Stock-Out Risk First",
                        "Medicine Name (A–Z, Low Stock on Top)",
                    ],
                    key="inv_sort_f",
                )

            filtered = enriched
            if inv_q.strip():
                ql = inv_q.strip().lower()
                filtered = [
                    r for r in filtered
                    if ql in r["medicine_name"].lower()
                    or ql in (r.get("category") or "").lower()
                    or ql in (r.get("strength") or "").lower()
                ]
            if status_f == "Low Stock & Out of Stock":
                filtered = [r for r in filtered if r["needs_alert"]]
            elif status_f == "Low Stock Only":
                filtered = [r for r in filtered if r["is_low_stock"]]
            elif status_f == "Out of Stock (=0)":
                filtered = [r for r in filtered if r["is_out_of_stock"]]
            elif status_f == "AI / ML High Risk":
                filtered = [r for r in filtered if r["ai_risk_level"] in ("Critical", "High")]
            elif status_f == "In Stock (>0)":
                filtered = [r for r in filtered if r["qty"] > 0]

            filtered = sort_enriched_inventory(filtered, sort_by)

            df = pd.DataFrame([
                {
                    "#": idx,
                    "Medicine Name": r["medicine_name"],
                    "Strength & Form": f"{r['strength']} · {r['dosage_form']}",
                    "Price per Pack (₹)": format_inr(r["price"]),
                    "Quantity": int(r["qty"]),
                    "Minimum Stock": int(r["min_stock"]),
                    "Stock Status": r["stock_status"],
                    "AI / ML Risk": r["ai_risk_level"],
                    "Est. Days Left": float(r["ai_days_left"]),
                    "AI Reorder Qty": int(r["ai_reorder_qty"]),
                    "AI Engine": r["ai_method"],
                    "Updated": format_timestamp_short(r["updated_at"]),
                }
                for idx, r in enumerate(filtered, start=1)
            ])

            if df.empty:
                st.info("No medicines match the current search/filter criteria.")
            else:
                st.dataframe(
                    _style_stock_control_df(df),
                    width="stretch",
                    hide_index=True,
                    key=f"inv_main_styled_df_{pharmacy['pharmacy_id']}",
                )

                ex1, ex2 = st.columns(2)
                with ex1:
                    st.download_button(
                        "📥 Export Stock Control Report (CSV)",
                        data=dataframe_to_csv_bytes(df),
                        file_name=f"stock_control_report_{pharmacy['pharmacy_id']}.csv",
                        mime="text/csv",
                        width="stretch",
                    )
                with ex2:
                    st.download_button(
                        "📊 Export Stock Control Report (Excel)",
                        data=dataframe_to_excel_bytes(df, sheet_name="StockControl"),
                        file_name=f"stock_control_report_{pharmacy['pharmacy_id']}.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        width="stretch",
                    )

    with tab_hist:
        hist_rows = get_pharmacy_stock_history(pharmacy["pharmacy_id"])
        if not hist_rows:
            st.info("No stock movements recorded yet. Stock changes from sales, updates, and reservations appear here.")
        else:
            hdf = pd.DataFrame([
                {
                    "Medicine": f"{h['medicine_name']} ({h['strength']})",
                    "Action": h["change_type"],
                    "Before": h["quantity_before"],
                    "Change": f"{h['quantity_change']:+d}",
                    "After": h["quantity_after"],
                }
                for h in hist_rows
            ])
            st.dataframe(hdf, width="stretch", hide_index=True, key=f"inv_hist_df_{pharmacy['pharmacy_id']}")
            st.download_button(
                "📥 Download Stock History CSV",
                data=dataframe_to_csv_bytes(hdf),
                file_name=f"stock_history_{pharmacy['pharmacy_id']}.csv",
                mime="text/csv",
            )

    with tab_import:
        imp_flash = st.session_state.pop("inv_import_flash", None)
        if imp_flash:
            st.success(imp_flash["msg"])
            s_info = imp_flash.get("summary") or {}
            render_kpi_cards(
                [
                    {"label": "Saved to Medicine Management", "value": int(s_info.get("imported_count", 0)), "tone": "green"},
                    {"label": "Total Stock Units", "value": int(s_info.get("total_units", 0)), "tone": "blue"},
                    {"label": "Calculated Stock Value", "value": format_inr(float(s_info.get("total_value", 0.0))), "tone": "blue"},
                    {
                        "label": "Low / Out of Stock",
                        "value": f"{int(s_info.get('low_stock_count', 0))} / {int(s_info.get('out_of_stock_count', 0))}",
                        "tone": "amber" if (s_info.get("low_stock_count", 0) or s_info.get("out_of_stock_count", 0)) else "green",
                    },
                ],
                columns_per_row=4,
            )
            if imp_flash.get("rows"):
                st.dataframe(pd.DataFrame(imp_flash["rows"]), width="stretch", hide_index=True)

        template_df = pd.DataFrame([
            {
                "medicine_name": "Metformin",
                "strength": "850 mg",
                "dosage_form": "Tablet",
                "price": 52.00,
                "quantity": 60,
                "min_stock_level": 15,
                "category": "Diabetes Care",
                "manufacturer": "USV",
            }
        ])
        d1, d2 = st.columns(2)
        with d1:
            st.download_button(
                "Download Sample CSV Template",
                data=dataframe_to_csv_bytes(template_df),
                file_name="medifind_medicine_template.csv",
                mime="text/csv",
                width="stretch",
            )
        with d2:
            st.download_button(
                "Download Sample Excel Template",
                data=dataframe_to_excel_bytes(template_df, sheet_name="MedicineList"),
                file_name="medifind_medicine_template.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                width="stretch",
            )

        uploaded_file = st.file_uploader("Upload CSV or Excel (.xlsx) Medicine List", type=["csv", "xlsx"])
        if uploaded_file is not None:
            try:
                upload_df = (
                    pd.read_csv(BytesIO(uploaded_file.getvalue()))
                    if uploaded_file.name.lower().endswith(".csv")
                    else pd.read_excel(BytesIO(uploaded_file.getvalue()), engine="openpyxl")
                )
                calc_rows, calc_errs, calc_summary = preview_medicine_import_calculations(pharmacy["pharmacy_id"], upload_df)
                if calc_rows:
                    render_kpi_cards(
                        [
                            {"label": "Detected Medicines", "value": int(calc_summary.get("row_count", 0)), "tone": "blue"},
                            {"label": "Calculated Units", "value": int(calc_summary.get("total_units", 0)), "tone": "blue"},
                            {"label": "Calculated Total Value", "value": format_inr(float(calc_summary.get("total_value", 0.0))), "tone": "green"},
                            {
                                "label": "Low / Out Detected",
                                "value": f"{int(calc_summary.get('low_stock_count', 0))} / {int(calc_summary.get('out_of_stock_count', 0))}",
                                "tone": "amber" if (calc_summary.get("low_stock_count", 0) or calc_summary.get("out_of_stock_count", 0)) else "green",
                            },
                        ],
                        columns_per_row=4,
                    )
                    calc_preview_df = pd.DataFrame([
                        {
                            "Medicine Name": r["medicine_name"],
                            "Strength & Form": f"{r['strength']} · {r['dosage_form']}",
                            "Price per Pack (₹)": format_inr(r["price"]),
                            "Quantity": int(r["quantity"]),
                            "Minimum Stock": int(r["min_stock_level"]),
                            "Stock Value (₹)": format_inr(r["stock_value"]),
                            "Calculated Status": r["calc_status"],
                            "Est. Days Left": float(r["est_days_left"]),
                            "AI Reorder Qty": int(r["recommended_reorder"]),
                        }
                        for r in calc_rows
                    ])
                    st.dataframe(calc_preview_df, width="stretch", hide_index=True, key=f"inv_imp_calc_df_{pharmacy['pharmacy_id']}")
                else:
                    st.dataframe(upload_df.head(20), width="stretch", hide_index=True)

                if calc_errs:
                    st.warning("Validation notes:\n" + "\n".join(calc_errs[:10]))

                if st.button("📊 Calculate & Save to Medicine Management", type="primary", width="stretch"):
                    imported, errs, saved_rows, summary = calculate_and_import_medicine_list(
                        owner_id=user["user_id"],
                        owner_name=user["full_name"],
                        pharmacy_id=pharmacy["pharmacy_id"],
                        df=upload_df,
                    )
                    if imported > 0:
                        for iid in summary.get("saved_ids", []):
                            _record_recent_session_id(iid)
                        st.session_state["inv_import_flash"] = {
                            "msg": f"Calculated and saved {imported} medicine(s) to Medicine Management & Inventory Stock Control!",
                            "summary": summary,
                            "rows": [
                                {
                                    "Medicine Name": r["medicine_name"],
                                    "Price per Pack (₹)": format_inr(r["price"]),
                                    "Quantity": int(r["quantity"]),
                                    "Minimum Stock": int(r["min_stock_level"]),
                                    "Stock Value (₹)": format_inr(r["stock_value"]),
                                    "Status": r["calc_status"],
                                }
                                for r in saved_rows
                            ],
                        }
                        st.rerun()
                    if errs:
                        st.error("Validation issues encountered:\n" + "\n".join(errs[:15]))
            except Exception as exc:
                st.error(f"Could not read uploaded file: {exc}")


def render_low_stock_alerts(user: dict[str, Any]) -> None:
    """Render AI/ML Low Stock & Out-of-Stock Alerts for the active pharmacy (sorted Low Stock first)."""
    render_section_header(
        "⚠️ AI / ML Low Stock & Out-of-Stock Alerts",
        "Automated shortage & out-of-stock alerts across Medicine Management items using stock thresholds and demand prediction.",
    )
    pharmacy = render_pharmacy_selector(user["user_id"])
    if pharmacy is None:
        st.warning("Register a pharmacy first.")
        return

    all_items = get_pharmacy_inventory(pharmacy["pharmacy_id"])
    saved_items = get_saved_pharmacy_medicines(pharmacy["pharmacy_id"])
    target_items = saved_items if saved_items else all_items

    enriched = sort_enriched_inventory(analyze_inventory_with_ml(pharmacy["pharmacy_id"], target_items), "Increasing")
    out_items = [r for r in enriched if r["is_out_of_stock"]]
    low_items = [r for r in enriched if r["is_low_stock"]]
    alert_items = [r for r in enriched if r["needs_alert"]]

    if not alert_items:
        st.success(f"All medicines at {pharmacy['name']} are currently healthy above minimum stock thresholds & AI demand risk!")
    else:
        if out_items:
            st.error(f"🚨 Out-of-Stock Alert: {len(out_items)} medicine(s) have 0 stock remaining!")
        if low_items:
            st.warning(f"⚠️ Low Stock AI/ML Alert: {len(low_items)} medicine(s) are low in stock or predicted to run low within 7 days.")

        df = pd.DataFrame([
            {
                "Medicine Name": r["medicine_name"],
                "Strength & Form": f"{r['strength']} · {r['dosage_form']}",
                "Price per Pack (₹)": format_inr(r["price"]),
                "Quantity": int(r["qty"]),
                "Minimum Stock": int(r["min_stock"]),
                "Stock Status": r["stock_status"],
                "AI / ML Risk": r["ai_risk_level"],
                "Est. Days Left": float(r["ai_days_left"]),
                "AI Reorder Qty": int(r["ai_reorder_qty"]),
                "Last Updated": format_timestamp_short(r["updated_at"]),
            }
            for r in alert_items
        ])
        st.dataframe(_style_stock_control_df(df), width="stretch", hide_index=True)
