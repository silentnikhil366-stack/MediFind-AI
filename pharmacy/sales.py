"""Transactional sales recording, multi-item billing, discounts, invoices & Stock_History updates."""

from datetime import date, timedelta
from html import escape
from pathlib import Path
import secrets
from typing import Any, Optional, Tuple

import pandas as pd
import streamlit as st

from database.db import fetch_all, fetch_one, transaction
from pharmacy.inventory import _record_stock_history_conn, get_pharmacy_inventory
from pharmacy.profile import render_pharmacy_selector
from utils.helpers import format_inr, format_timestamp_short, log_activity
from utils.ui_components import render_html, render_kpi_cards, render_section_header


def _generate_invoice_number(pharmacy_id: int, sale_date_str: str) -> str:
    """Create a unique medical bill invoice identifier."""
    day_compact = sale_date_str.replace("-", "")
    return f"INV-{day_compact}-P{pharmacy_id:02d}-{secrets.token_hex(2).upper()}"


def record_sale(
    owner_id: int,
    owner_name: str,
    pharmacy_id: int,
    inventory_id: int,
    quantity_sold: int,
    sale_date: Optional[str] = None,
    discount_percent: float = 0.0,
    authorized_by: str = "",
    customer_name: str = "Walk-In Customer",
    invoice_number: Optional[str] = None,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, str, Optional[int]]:
    """Atomically validate stock, apply authorized discount, insert Sales + Sales_Details, deduct stock, and record Stock_History."""
    try:
        qty = int(quantity_sold)
    except (TypeError, ValueError):
        return False, "Quantity sold must be a positive integer.", None
    if qty <= 0:
        return False, "Quantity sold must be at least 1.", None

    try:
        disc_pct = float(discount_percent)
    except (TypeError, ValueError):
        return False, "Discount percentage must be numeric.", None
    if disc_pct < 0 or disc_pct > 50:
        return False, "Authorized discount must be between 0% and 50%.", None
    if disc_pct > 0 and not (authorized_by or "").strip():
        return False, "Discount authorization (owner/manager approval name) is required for discounts > 0%.", None

    eff_date = sale_date or date.today().strftime("%Y-%m-%d")
    eff_inv_no = (invoice_number or _generate_invoice_number(pharmacy_id, eff_date)).strip()
    clean_cust = (customer_name or "Walk-In Customer").strip() or "Walk-In Customer"
    clean_auth = (authorized_by or "").strip()

    with transaction(db_path) as conn:
        inv = conn.execute(
            """
            SELECT i.*, p.owner_id, p.name AS pharmacy_name, m.name AS medicine_name, m.strength, m.dosage_form
            FROM Inventory i
            INNER JOIN Pharmacies p ON p.pharmacy_id = i.pharmacy_id
            INNER JOIN Medicines m ON m.medicine_id = i.medicine_id
            WHERE i.inventory_id = ? AND i.pharmacy_id = ?
            """,
            (inventory_id, pharmacy_id),
        ).fetchone()

        if inv is None or inv["owner_id"] != owner_id:
            return False, "Unauthorized or medicine batch not found for this pharmacy.", None

        available = int(inv["quantity"])
        if qty > available:
            return False, f"Insufficient stock: requested {qty}, but only {available} unit(s) available.", None

        new_qty = available - qty
        unit_price = float(inv["price"])
        gross_total = round(unit_price * qty, 2)
        disc_amount = round(gross_total * (disc_pct / 100.0), 2)
        net_total = round(max(0.0, gross_total - disc_amount), 2)

        conn.execute(
            """
            UPDATE Inventory
            SET quantity = ?, updated_at = datetime('now', 'localtime')
            WHERE inventory_id = ?
            """,
            (new_qty, inventory_id),
        )
        cur = conn.execute(
            """
            INSERT INTO Sales (
                invoice_number, pharmacy_id, inventory_id, medicine_id,
                quantity_sold, unit_price, discount_percent, discount_amount,
                net_amount, total_amount, customer_name, authorized_by,
                sale_date, recorded_by, is_demo_data
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (
                eff_inv_no,
                pharmacy_id,
                inventory_id,
                inv["medicine_id"],
                qty,
                unit_price,
                disc_pct,
                disc_amount,
                net_total,
                net_total,
                clean_cust,
                clean_auth,
                eff_date,
                owner_id,
            ),
        )
        sale_id = int(cur.lastrowid)
        med_label = f"{inv['medicine_name']} ({inv['strength']} · {inv['dosage_form']})"
        conn.execute(
            """
            INSERT INTO Sales_Details (sale_id, inventory_id, medicine_id, medicine_label, batch_number, quantity, unit_price, line_total)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (sale_id, inventory_id, inv["medicine_id"], med_label, inv["batch_number"], qty, unit_price, net_total),
        )
        _record_stock_history_conn(
            conn,
            pharmacy_id,
            inventory_id,
            int(inv["medicine_id"]),
            "Counter Sale",
            available,
            new_qty,
            f"Invoice {eff_inv_no}",
            owner_id,
            owner_name,
        )

    log_activity(
        actor_id=owner_id,
        actor_role="pharmacy_owner",
        actor_name=owner_name,
        pharmacy_id=pharmacy_id,
        activity_type="Sales Recorded",
        description=(
            f"Invoice {eff_inv_no}: sold {qty} unit(s) of {inv['medicine_name']} {inv['strength']} "
            f"for {format_inr(net_total)} at {inv['pharmacy_name']} (Remaining stock: {new_qty})."
        ),
        db_path=db_path,
    )
    return True, f"Invoice {eff_inv_no} recorded! Stock reduced from {available} to {new_qty}.", sale_id


def record_multi_item_sale(
    owner_id: int,
    owner_name: str,
    pharmacy_id: int,
    cart_items: list[dict[str, Any]],
    discount_percent: float = 0.0,
    authorized_by: str = "",
    customer_name: str = "Walk-In Customer",
    sale_date: Optional[str] = None,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, str, Optional[str]]:
    """Atomically record a multi-medicine POS sale under one Invoice Number with discount & Stock_History audit."""
    if not cart_items:
        return False, "Add at least one medicine to the bill cart.", None
    try:
        disc_pct = float(discount_percent)
    except (TypeError, ValueError):
        return False, "Discount percentage must be numeric.", None
    if disc_pct < 0 or disc_pct > 50:
        return False, "Authorized discount must be between 0% and 50%.", None
    if disc_pct > 0 and not (authorized_by or "").strip():
        return False, "Discount authorization (owner/manager name) is required when discount > 0%.", None

    eff_date = sale_date or date.today().strftime("%Y-%m-%d")
    inv_no = _generate_invoice_number(pharmacy_id, eff_date)
    clean_cust = (customer_name or "Walk-In Customer").strip() or "Walk-In Customer"
    clean_auth = (authorized_by or "").strip()

    # Combine duplicate inventory_id items safely before validation
    qty_by_inv: dict[int, int] = {}
    for item in cart_items:
        iid = int(item["inventory_id"])
        q = int(item["quantity"])
        if q <= 0:
            return False, "Each medicine quantity must be at least 1.", None
        qty_by_inv[iid] = qty_by_inv.get(iid, 0) + q

    with transaction(db_path) as conn:
        ph = conn.execute("SELECT owner_id, name FROM Pharmacies WHERE pharmacy_id = ?", (pharmacy_id,)).fetchone()
        if ph is None or ph["owner_id"] != owner_id:
            return False, "Unauthorized pharmacy access.", None

        resolved: list[tuple[Any, int]] = []
        for iid, req_qty in qty_by_inv.items():
            inv = conn.execute(
                """
                SELECT i.*, m.name AS medicine_name, m.strength, m.dosage_form
                FROM Inventory i
                INNER JOIN Medicines m ON m.medicine_id = i.medicine_id
                WHERE i.inventory_id = ? AND i.pharmacy_id = ?
                """,
                (iid, pharmacy_id),
            ).fetchone()
            if inv is None:
                return False, f"Inventory batch #{iid} not found.", None
            avail = int(inv["quantity"])
            if req_qty > avail:
                return False, f"Insufficient stock for {inv['medicine_name']} ({inv['strength']}): requested {req_qty}, available {avail}.", None
            resolved.append((inv, req_qty))

        total_bill_net = 0.0
        for inv, req_qty in resolved:
            avail = int(inv["quantity"])
            new_qty = avail - req_qty
            unit_p = float(inv["price"])
            gross = round(unit_p * req_qty, 2)
            disc_amt = round(gross * (disc_pct / 100.0), 2)
            net_amt = round(max(0.0, gross - disc_amt), 2)
            total_bill_net += net_amt

            conn.execute(
                "UPDATE Inventory SET quantity = ?, updated_at = datetime('now', 'localtime') WHERE inventory_id = ?",
                (new_qty, inv["inventory_id"]),
            )
            cur = conn.execute(
                """
                INSERT INTO Sales (
                    invoice_number, pharmacy_id, inventory_id, medicine_id,
                    quantity_sold, unit_price, discount_percent, discount_amount,
                    net_amount, total_amount, customer_name, authorized_by,
                    sale_date, recorded_by, is_demo_data
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    inv_no,
                    pharmacy_id,
                    inv["inventory_id"],
                    inv["medicine_id"],
                    req_qty,
                    unit_p,
                    disc_pct,
                    disc_amt,
                    net_amt,
                    net_amt,
                    clean_cust,
                    clean_auth,
                    eff_date,
                    owner_id,
                ),
            )
            sale_id = int(cur.lastrowid)
            med_label = f"{inv['medicine_name']} ({inv['strength']} · {inv['dosage_form']})"
            conn.execute(
                """
                INSERT INTO Sales_Details (sale_id, inventory_id, medicine_id, medicine_label, batch_number, quantity, unit_price, line_total)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (sale_id, inv["inventory_id"], inv["medicine_id"], med_label, inv["batch_number"], req_qty, unit_p, net_amt),
            )
            _record_stock_history_conn(
                conn,
                pharmacy_id,
                int(inv["inventory_id"]),
                int(inv["medicine_id"]),
                "Counter Sale",
                avail,
                new_qty,
                f"Invoice {inv_no}",
                owner_id,
                owner_name,
            )

    log_activity(
        actor_id=owner_id,
        actor_role="pharmacy_owner",
        actor_name=owner_name,
        pharmacy_id=pharmacy_id,
        activity_type="Sales Recorded",
        description=f"POS Invoice {inv_no}: {len(resolved)} medicine line(s), Net Total {format_inr(total_bill_net)} (Discount {disc_pct}%).",
        db_path=db_path,
    )
    return True, f"Bill recorded cleanly! Invoice: {inv_no} (Net Total: {format_inr(total_bill_net)}).", inv_no


def get_pharmacy_sales(pharmacy_id: int, db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    """Return chronological sales history for a pharmacy."""
    return fetch_all(
        """
        SELECT
            s.*,
            m.name AS medicine_name,
            m.strength,
            m.dosage_form
        FROM Sales s
        INNER JOIN Medicines m ON m.medicine_id = s.medicine_id
        WHERE s.pharmacy_id = ?
        ORDER BY s.sale_date DESC, s.sale_id DESC
        """,
        (pharmacy_id,),
        db_path=db_path,
    )


def get_invoice_rows(pharmacy_id: int, invoice_number: str, db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    """Fetch itemized lines belonging to an invoice number."""
    return fetch_all(
        """
        SELECT s.*, m.name AS medicine_name, m.strength, m.dosage_form, i.batch_number
        FROM Sales s
        INNER JOIN Medicines m ON m.medicine_id = s.medicine_id
        INNER JOIN Inventory i ON i.inventory_id = s.inventory_id
        WHERE s.pharmacy_id = ? AND s.invoice_number = ?
        ORDER BY s.sale_id ASC
        """,
        (pharmacy_id, invoice_number),
        db_path=db_path,
    )


def build_printable_invoice_html(pharmacy: dict[str, Any], invoice_number: str, rows: list[dict[str, Any]]) -> str:
    """Generate clean printable HTML bill receipt for pharmacy counter sales."""
    first = rows[0] if rows else {}
    cust = escape(str(first.get("customer_name") or "Walk-In Customer"))
    dt_str = escape(str(first.get("created_at") or first.get("sale_date") or ""))
    disc_pct = float(first.get("discount_percent") or 0.0)
    auth_by = escape(str(first.get("authorized_by") or ""))
    gross_sum = sum(float(r["unit_price"]) * int(r["quantity_sold"]) for r in rows)
    disc_sum = sum(float(r.get("discount_amount") or 0.0) for r in rows)
    net_sum = sum(float(r["total_amount"]) for r in rows)

    line_html = "".join(
        f"<tr>"
        f"<td style='padding:8px;border-bottom:1px solid #E2E8F0;'>{escape(r['medicine_name'])} {escape(r['strength'])} ({escape(r['dosage_form'])})</td>"
        f"<td style='padding:8px;border-bottom:1px solid #E2E8F0;'>{escape(r.get('batch_number', ''))}</td>"
        f"<td style='padding:8px;border-bottom:1px solid #E2E8F0;text-align:right;'>{int(r['quantity_sold'])}</td>"
        f"<td style='padding:8px;border-bottom:1px solid #E2E8F0;text-align:right;'>{escape(format_inr(r['unit_price']))}</td>"
        f"<td style='padding:8px;border-bottom:1px solid #E2E8F0;text-align:right;'>{escape(format_inr(float(r['unit_price']) * int(r['quantity_sold'])))}</td>"
        f"</tr>"
        for r in rows
    )

    disc_row = (
        f"<div>Discount ({disc_pct:.1f}%{' · Auth: ' + auth_by if auth_by else ''}): -{escape(format_inr(disc_sum))}</div>"
        if disc_sum > 0
        else ""
    )
    return (
        f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>Invoice {escape(invoice_number)}</title></head>"
        f"<body style='font-family:Inter,Arial,sans-serif;background:#FFFFFF;color:#0F172A;padding:20px;max-width:680px;margin:auto;'>"
        f"<div style='border:1px solid #CBD5E1;border-radius:12px;padding:20px;'>"
        f"<div style='display:flex;justify-content:space-between;align-items:flex-start;border-bottom:2px solid #0E5CD6;padding-bottom:12px;margin-bottom:12px;'>"
        f"<div><h2 style='margin:0;color:#0E5CD6;'>{escape(pharmacy['name'])}</h2>"
        f"<div style='font-size:13px;color:#475569;'>{escape(pharmacy['address'])} &middot; Tel: {escape(pharmacy['contact_number'])}</div></div>"
        f"<div style='text-align:right;'><div style='font-weight:800;color:#0B2545;'>MEDICAL BILL / INVOICE</div>"
        f"<div style='font-size:13px;'><b>No:</b> {escape(invoice_number)}<br/><b>Date:</b> {dt_str}</div></div></div>"
        f"<div style='margin-bottom:12px;font-size:13.5px;'><b>Customer:</b> {cust}</div>"
        f"<table style='width:100%;border-collapse:collapse;font-size:13.5px;'>"
        f"<thead><tr style='background:#F1F5F9;'><th style='padding:8px;text-align:left;'>Medicine</th><th style='padding:8px;text-align:left;'>Batch</th>"
        f"<th style='padding:8px;text-align:right;'>Qty</th><th style='padding:8px;text-align:right;'>Rate</th><th style='padding:8px;text-align:right;'>Amount</th></tr></thead>"
        f"<tbody>{line_html}</tbody></table>"
        f"<div style='margin-top:14px;text-align:right;font-size:14px;line-height:1.6;'>"
        f"<div>Subtotal: {escape(format_inr(gross_sum))}</div>{disc_row}"
        f"<div style='font-size:17px;font-weight:800;color:#0E9F6E;'>Net Payable: {escape(format_inr(net_sum))}</div>"
        f"</div></div></body></html>"
    )


def render_record_sales(user: dict[str, Any]) -> None:
    """Render POS Sales Billing (multi-item + discounts + printable invoice), Daily/Weekly/Monthly metrics & Sales History."""
    render_section_header(
        "🧾 Record Sales & Billing",
        "Record multi-item counter sales with authorized discounts, unique invoice numbers, printable bills & automatic stock deduction.",
    )
    pharmacy = render_pharmacy_selector(user["user_id"])
    if pharmacy is None:
        st.warning("Register a pharmacy first.")
        return

    sales_rows = get_pharmacy_sales(pharmacy["pharmacy_id"])
    today = date.today()
    today_str = today.strftime("%Y-%m-%d")
    week_ago = (today - timedelta(days=6)).strftime("%Y-%m-%d")
    month_prefix = today.strftime("%Y-%m")

    today_rev = sum(float(s["total_amount"]) for s in sales_rows if str(s["sale_date"]) == today_str)
    weekly_rev = sum(float(s["total_amount"]) for s in sales_rows if str(s["sale_date"]) >= week_ago)
    monthly_rev = sum(float(s["total_amount"]) for s in sales_rows if str(s["sale_date"]).startswith(month_prefix))

    render_kpi_cards(
        [
            {"label": "Today's Sales", "value": format_inr(today_rev), "tone": "green"},
            {"label": "Weekly Sales (7d)", "value": format_inr(weekly_rev), "tone": "blue"},
            {"label": "Monthly Revenue", "value": format_inr(monthly_rev), "tone": "teal"},
            {"label": "Total Transactions", "value": len(sales_rows), "tone": "blue"},
        ],
        columns_per_row=4,
    )

    cart_key = f"pos_cart_{pharmacy['pharmacy_id']}"
    if cart_key not in st.session_state:
        st.session_state[cart_key] = []

    items = [r for r in get_pharmacy_inventory(pharmacy["pharmacy_id"]) if int(r["quantity"]) > 0]
    c_pos, c_bill = st.columns([1.2, 1.1])

    with c_pos:
        with st.container(border=True):
            st.markdown("#### 🛒 Add Medicine to Bill")
            if not items:
                st.info("No medicines with positive stock are available to sell.")
            else:
                inv_map = {r["inventory_id"]: r for r in items}
                selected_inv_id = st.selectbox(
                    "Select Medicine Batch",
                    options=list(inv_map.keys()),
                    format_func=lambda iid: (
                        f"{inv_map[iid]['medicine_name']} ({inv_map[iid]['strength']} · {inv_map[iid]['dosage_form']}) "
                        f"— Stock: {inv_map[iid]['quantity']} | {format_inr(inv_map[iid]['price'])}"
                    ),
                    key="pos_med_sel",
                )
                chosen = inv_map[selected_inv_id]
                q1, q2 = st.columns(2)
                with q1:
                    qty_to_add = st.number_input("Quantity", min_value=1, max_value=max(1, int(chosen["quantity"])), value=1, step=1, key="pos_qty_in")
                with q2:
                    st.metric("Selling Price / Unit", format_inr(chosen["price"]))

                b1, b2 = st.columns(2)
                with b1:
                    if st.button("➕ Add to Bill Cart", type="secondary", width="stretch", key="pos_add_cart_btn"):
                        cart = st.session_state[cart_key]
                        existing = next((x for x in cart if x["inventory_id"] == selected_inv_id), None)
                        new_q = (existing["quantity"] if existing else 0) + int(qty_to_add)
                        if new_q > int(chosen["quantity"]):
                            st.error(f"Cannot exceed available stock ({chosen['quantity']} units).")
                        else:
                            if existing:
                                existing["quantity"] = new_q
                            else:
                                cart.append(
                                    {
                                        "inventory_id": selected_inv_id,
                                        "label": f"{chosen['medicine_name']} ({chosen['strength']})",
                                        "unit_price": float(chosen["price"]),
                                        "quantity": int(qty_to_add),
                                    }
                                )
                            st.rerun()
                with b2:
                    if st.button("⚡ Quick Single-Item Sale", type="primary", width="stretch", key="pos_quick_sale_btn"):
                        ok, msg, sid = record_sale(
                            owner_id=user["user_id"],
                            owner_name=user["full_name"],
                            pharmacy_id=pharmacy["pharmacy_id"],
                            inventory_id=selected_inv_id,
                            quantity_sold=int(qty_to_add),
                        )
                        if ok and sid:
                            row_s = fetch_one("SELECT invoice_number FROM Sales WHERE sale_id = ?", (sid,))
                            if row_s:
                                st.session_state["last_printed_invoice"] = row_s["invoice_number"]
                            st.success(msg)
                            st.rerun()
                        else:
                            st.error(msg)

    with c_bill:
        with st.container(border=True):
            st.markdown("#### 🧾 Current Bill & Checkout")
            cart = st.session_state[cart_key]
            if not cart:
                st.caption("Cart is empty. Add medicines from the left panel or use Quick Single-Item Sale.")
            else:
                subtotal = sum(item["unit_price"] * item["quantity"] for item in cart)
                cart_df = pd.DataFrame([
                    {
                        "Medicine": it["label"],
                        "Qty": it["quantity"],
                        "Price": format_inr(it["unit_price"]),
                        "Subtotal": format_inr(it["unit_price"] * it["quantity"]),
                    }
                    for it in cart
                ])
                st.dataframe(cart_df, width="stretch", hide_index=True)

                cust_name = st.text_input("Customer Name", value="Walk-In Customer", key="pos_cust_name")
                d_col1, d_col2 = st.columns(2)
                with d_col1:
                    disc_pct = st.number_input("Authorized Discount (%)", min_value=0.0, max_value=50.0, value=0.0, step=1.0, key="pos_disc_pct")
                with d_col2:
                    auth_by = st.text_input(
                        "Discount Authorized By",
                        value=user["full_name"] if disc_pct > 0 else "",
                        placeholder="Owner / Manager name",
                        key="pos_disc_auth",
                    )
                sale_day = st.date_input("Transaction Date", value=today, key="pos_sale_date")

                disc_amt = round(subtotal * (float(disc_pct) / 100.0), 2)
                net_total = round(max(0.0, subtotal - disc_amt), 2)
                st.markdown(f"**Subtotal:** {format_inr(subtotal)} | **Discount:** -{format_inr(disc_amt)} | **Net Total:** {format_inr(net_total)}")

                chk1, chk2 = st.columns([2, 1])
                with chk1:
                    if st.button("✅ Generate Invoice & Deduct Stock", type="primary", width="stretch", key="pos_checkout_btn"):
                        ok, msg, inv_no = record_multi_item_sale(
                            owner_id=user["user_id"],
                            owner_name=user["full_name"],
                            pharmacy_id=pharmacy["pharmacy_id"],
                            cart_items=cart,
                            discount_percent=float(disc_pct),
                            authorized_by=auth_by,
                            customer_name=cust_name,
                            sale_date=sale_day.strftime("%Y-%m-%d"),
                        )
                        if ok:
                            st.session_state[cart_key] = []
                            st.session_state["last_printed_invoice"] = inv_no
                            st.success(msg)
                            st.rerun()
                        else:
                            st.error(msg)
                with chk2:
                    if st.button("Clear Cart", type="secondary", width="stretch", key="pos_clear_cart_btn"):
                        st.session_state[cart_key] = []
                        st.rerun()

    # Printable Bill / Invoice Preview Section
    inv_numbers = list(dict.fromkeys(s["invoice_number"] for s in sales_rows if s.get("invoice_number")))
    if inv_numbers:
        st.divider()
        render_section_header("🖨️ Printable Medical Bill / Invoice", "Select any recorded invoice to inspect or download a printable HTML receipt.")
        default_inv = st.session_state.get("last_printed_invoice")
        def_idx = inv_numbers.index(default_inv) if default_inv in inv_numbers else 0
        chosen_inv = st.selectbox("Select Invoice Number", options=inv_numbers, index=def_idx, key="pos_view_inv_sel")
        inv_rows = get_invoice_rows(pharmacy["pharmacy_id"], chosen_inv)
        if inv_rows:
            bill_html = build_printable_invoice_html(pharmacy, chosen_inv, inv_rows)
            with st.expander(f"Preview Printable Bill — {chosen_inv}", expanded=(chosen_inv == default_inv)):
                # Compact inline card summary inside Streamlit + full printable HTML download
                first_r = inv_rows[0]
                summary_rows = "".join(
                    f"<li>{escape(r['medicine_name'])} {escape(r['strength'])} &times; {int(r['quantity_sold'])} = {escape(format_inr(r['total_amount']))}</li>"
                    for r in inv_rows
                )
                net_inv = sum(float(r["total_amount"]) for r in inv_rows)
                render_html(
                    f'<div class="mf-card">'
                    f'<b>{escape(pharmacy["name"])}</b> &middot; Invoice <b>{escape(chosen_inv)}</b><br/>'
                    f'<small>Customer: {escape(str(first_r.get("customer_name") or "Walk-In Customer"))} &middot; '
                    f'Time: {escape(format_timestamp_short(first_r["created_at"]))} &middot; '
                    f'Discount: {float(first_r.get("discount_percent") or 0.0):.1f}%</small>'
                    f'<ul style="margin:0.4rem 0;">{summary_rows}</ul>'
                    f'<b>Net Total: {escape(format_inr(net_inv))}</b></div>'
                )
                st.download_button(
                    f"🖨️ Download Printable Bill ({chosen_inv}.html)",
                    data=bill_html.encode("utf-8"),
                    file_name=f"{chosen_inv}.html",
                    mime="text/html",
                    type="primary",
                )

    st.divider()
    st.markdown("#### Complete Sales History")
    if not sales_rows:
        st.info("No sales recorded yet for this pharmacy.")
    else:
        df = pd.DataFrame([
            {
                "Invoice": s.get("invoice_number") or f"INV-{s['sale_id']}",
                "Customer": s.get("customer_name") or "Walk-In Customer",
                "Medicine": f"{s['medicine_name']} ({s['strength']} · {s['dosage_form']})",
                "Qty Sold": s["quantity_sold"],
                "Unit Price": format_inr(s["unit_price"]),
                "Discount %": f"{float(s.get('discount_percent') or 0.0):.1f}%",
                "Total Amount": format_inr(s["total_amount"]),
                "Sale Date": s["sale_date"],
                "Recorded At": format_timestamp_short(s["created_at"]),
                "Source": "DEMO DATA" if s["is_demo_data"] else "Live DB",
            }
            for s in sales_rows
        ])
        st.dataframe(df, width="stretch", hide_index=True)
