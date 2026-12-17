"""Customer medicine reservation workflow and demo prepayment."""

from pathlib import Path
import secrets
from typing import Any, Optional, Tuple

import pandas as pd
import streamlit as st

from database.db import fetch_all, fetch_one, transaction
from utils.helpers import format_inr, format_timestamp_short, log_activity
from utils.ui_components import render_callout, render_section_header

RESERVATION_STATUSES = [
    "Pending",
    "Accepted",
    "Rejected",
    "Ready for Pickup",
    "Completed",
    "Cancelled",
]


def create_reservation(
    customer_id: int,
    pharmacy_id: int,
    inventory_id: int,
    quantity: int,
    prepayment_mode: str = "Pay at Pharmacy",
    notes: str = "",
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, str, Optional[int]]:
    """Create a medicine reservation with stock validation and optional DEMO prepayment."""
    try:
        qty = int(quantity)
    except (TypeError, ValueError):
        return False, "Quantity must be a positive whole number.", None
    if qty <= 0:
        return False, "Requested quantity must be at least 1.", None

    with transaction(db_path) as conn:
        cust = conn.execute(
            "SELECT user_id, full_name, role, is_active FROM Users WHERE user_id = ?",
            (customer_id,),
        ).fetchone()
        if cust is None or cust["role"] != "customer" or not cust["is_active"]:
            return False, "Active customer account required to reserve medicines.", None

        inv = conn.execute(
            """
            SELECT
                i.inventory_id,
                i.pharmacy_id,
                i.medicine_id,
                i.quantity,
                i.price,
                m.name AS medicine_name,
                m.strength,
                m.dosage_form,
                p.name AS pharmacy_name,
                p.status AS pharmacy_status,
                u.is_active AS owner_active
            FROM Inventory i
            INNER JOIN Medicines m ON m.medicine_id = i.medicine_id
            INNER JOIN Pharmacies p ON p.pharmacy_id = i.pharmacy_id
            INNER JOIN Users u ON u.user_id = p.owner_id
            WHERE i.inventory_id = ? AND i.pharmacy_id = ?
            """,
            (inventory_id, pharmacy_id),
        ).fetchone()
        if inv is None:
            return False, "Selected medicine inventory record was not found at this pharmacy.", None
        if inv["pharmacy_status"] != "Approved" or not inv["owner_active"]:
            return False, "Reservations are allowed only at approved, active pharmacies.", None

        pending_row = conn.execute(
            """
            SELECT COALESCE(SUM(ri.quantity), 0) AS pending_qty
            FROM Reservation_Items ri
            INNER JOIN Reservations r ON r.reservation_id = ri.reservation_id
            WHERE ri.inventory_id = ? AND r.status = 'Pending'
            """,
            (inventory_id,),
        ).fetchone()
        pending_qty = int(pending_row["pending_qty"]) if pending_row else 0
        effective_available = int(inv["quantity"]) - pending_qty

        if qty > int(inv["quantity"]):
            return False, f"Requested quantity ({qty}) exceeds recorded stock ({inv['quantity']}).", None
        if qty > effective_available:
            return (
                False,
                f"Only {max(effective_available, 0)} unit(s) remain unreserved after accounting for pending requests.",
                None,
            )

        prepay_status = "Demo Prepaid" if prepayment_mode == "Demo Prepaid" else "Unpaid"
        prepay_ref = f"DEMO-PAY-{secrets.token_hex(3).upper()}" if prepay_status == "Demo Prepaid" else ""
        total_amount = round(float(inv["price"]) * qty, 2)

        cur = conn.execute(
            """
            INSERT INTO Reservations (customer_id, pharmacy_id, status, prepayment_status, prepayment_ref, total_amount, notes, is_demo_data)
            VALUES (?, ?, 'Pending', ?, ?, ?, ?, 0)
            """,
            (customer_id, pharmacy_id, prepay_status, prepay_ref, total_amount, (notes or "").strip()),
        )
        res_id = int(cur.lastrowid)

        conn.execute(
            """
            INSERT INTO Reservation_Items (reservation_id, inventory_id, medicine_id, quantity, unit_price)
            VALUES (?, ?, ?, ?, ?)
            """,
            (res_id, inventory_id, inv["medicine_id"], qty, float(inv["price"])),
        )

    log_activity(
        actor_id=customer_id,
        actor_role="customer",
        actor_name=cust["full_name"],
        pharmacy_id=pharmacy_id,
        activity_type="Reservations Created",
        description=(
            f"Reservation #{res_id} created for {inv['medicine_name']} {inv['strength']} {inv['dosage_form']} "
            f"(Qty: {qty}) at {inv['pharmacy_name']} [{prepay_status}]."
        ),
        db_path=db_path,
    )
    return True, f"Reservation #{res_id} submitted! Status: Pending.", res_id


def cancel_customer_reservation(
    customer_id: int,
    reservation_id: int,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, str]:
    """Allow customer to cancel a Pending or Accepted reservation safely."""
    with transaction(db_path) as conn:
        res = conn.execute(
            "SELECT * FROM Reservations WHERE reservation_id = ? AND customer_id = ?",
            (reservation_id, customer_id),
        ).fetchone()
        if res is None:
            return False, "Reservation not found."
        if res["status"] not in ("Pending", "Accepted", "Ready for Pickup"):
            return False, f"Cannot cancel a reservation that is already '{res['status']}'."

        cust = conn.execute("SELECT full_name FROM Users WHERE user_id = ?", (customer_id,)).fetchone()
        cust_name = cust["full_name"] if cust else f"Customer {customer_id}"

        if res["status"] in ("Accepted", "Ready for Pickup"):
            items = conn.execute(
                "SELECT inventory_id, medicine_id, quantity FROM Reservation_Items WHERE reservation_id = ?",
                (reservation_id,),
            ).fetchall()
            for item in items:
                inv_row = conn.execute("SELECT quantity FROM Inventory WHERE inventory_id = ?", (item["inventory_id"],)).fetchone()
                if inv_row is not None:
                    before_q = int(inv_row["quantity"])
                    after_q = before_q + int(item["quantity"])
                    conn.execute(
                        """
                        UPDATE Inventory
                        SET quantity = ?, updated_at = datetime('now', 'localtime')
                        WHERE inventory_id = ?
                        """,
                        (after_q, item["inventory_id"]),
                    )
                    conn.execute(
                        """
                        INSERT INTO Stock_History (
                            pharmacy_id, inventory_id, medicine_id, change_type,
                            quantity_change, quantity_before, quantity_after, reference_note, actor_id, actor_name
                        )
                        VALUES (?, ?, ?, 'Reservation Cancelled Release', ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            res["pharmacy_id"],
                            item["inventory_id"],
                            item["medicine_id"],
                            int(item["quantity"]),
                            before_q,
                            after_q,
                            f"Cancelled Reservation #{reservation_id}",
                            customer_id,
                            cust_name,
                        ),
                    )

        conn.execute(
            """
            UPDATE Reservations
            SET status = 'Cancelled', updated_at = datetime('now', 'localtime')
            WHERE reservation_id = ?
            """,
            (reservation_id,),
        )

    log_activity(
        actor_id=customer_id,
        actor_role="customer",
        actor_name=cust["full_name"] if cust else f"Customer {customer_id}",
        pharmacy_id=res["pharmacy_id"],
        activity_type="Reservation Cancelled",
        description=f"Customer cancelled reservation #{reservation_id}.",
        db_path=db_path,
    )
    return True, f"Reservation #{reservation_id} cancelled."


def get_customer_reservations(customer_id: int, db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    """Fetch full reservation history with pharmacy and medicine details for a customer."""
    return fetch_all(
        """
        SELECT
            r.reservation_id,
            r.status,
            r.prepayment_status,
            r.prepayment_ref,
            r.total_amount,
            r.notes,
            r.is_demo_data,
            r.created_at,
            r.updated_at,
            p.pharmacy_id,
            p.name AS pharmacy_name,
            p.address AS pharmacy_address,
            p.contact_number,
            ri.quantity,
            ri.unit_price,
            m.name AS medicine_name,
            m.strength,
            m.dosage_form
        FROM Reservations r
        INNER JOIN Pharmacies p ON p.pharmacy_id = r.pharmacy_id
        INNER JOIN Reservation_Items ri ON ri.reservation_id = r.reservation_id
        INNER JOIN Medicines m ON m.medicine_id = ri.medicine_id
        WHERE r.customer_id = ?
        ORDER BY r.created_at DESC, r.reservation_id DESC
        """,
        (customer_id,),
        db_path=db_path,
    )


def render_customer_reservations(user: dict[str, Any]) -> None:
    """Render the My Reservations page with creation form, demo prepayment, and tracking."""
    render_section_header(
        "📦 My Medicine Reservations",
        "Reserve medicines from approved active pharmacies and track pickup readiness in real time.",
    )
    render_callout(
        "Medicine availability may change. Please confirm stock with the pharmacy before travelling.",
        kind="warning",
        title="Availability Notice",
    )

    tab_track, tab_new = st.tabs(["Track My Reservations", "New Reservation"])

    with tab_new:
        approved_pharmacies = fetch_all(
            """
            SELECT p.pharmacy_id, p.name, p.address, p.contact_number
            FROM Pharmacies p
            INNER JOIN Users u ON u.user_id = p.owner_id
            WHERE p.status = 'Approved' AND u.is_active = 1
            ORDER BY p.name ASC
            """
        )
        if not approved_pharmacies:
            st.info("No approved active pharmacies with inventory are currently available.")
        else:
            default_ph_id = st.session_state.get("reserve_pharmacy_id")
            ph_options = {p["pharmacy_id"]: f"{p['name']} — {p['address']}" for p in approved_pharmacies}
            ph_ids = list(ph_options.keys())
            default_idx = ph_ids.index(default_ph_id) if default_ph_id in ph_ids else 0

            selected_ph_id = st.selectbox(
                "Select Participating Pharmacy",
                options=ph_ids,
                index=default_idx,
                format_func=lambda pid: ph_options[pid],
            )

            stock_items = fetch_all(
                """
                SELECT
                    i.inventory_id,
                    i.quantity,
                    i.price,
                    i.expiry_date,
                    m.name AS medicine_name,
                    m.strength,
                    m.dosage_form
                FROM Inventory i
                INNER JOIN Medicines m ON m.medicine_id = i.medicine_id
                WHERE i.pharmacy_id = ? AND i.quantity > 0
                ORDER BY m.name ASC, m.strength ASC
                """,
                (selected_ph_id,),
            )

            if not stock_items:
                st.warning("This pharmacy currently has no medicines in stock.")
            else:
                default_inv_id = st.session_state.get("reserve_inventory_id")
                inv_map = {item["inventory_id"]: item for item in stock_items}
                inv_ids = list(inv_map.keys())
                inv_idx = inv_ids.index(default_inv_id) if default_inv_id in inv_ids else 0

                selected_inv_id = st.selectbox(
                    "Select Medicine (Strength & Form kept distinct)",
                    options=inv_ids,
                    index=inv_idx,
                    format_func=lambda iid: (
                        f"{inv_map[iid]['medicine_name']} ({inv_map[iid]['strength']} · {inv_map[iid]['dosage_form']}) "
                        f"— Recorded Stock: {inv_map[iid]['quantity']} | {format_inr(inv_map[iid]['price'])}"
                    ),
                )
                chosen = inv_map[selected_inv_id]

                with st.form("customer_reservation_form"):
                    col1, col2 = st.columns(2)
                    with col1:
                        qty = st.number_input(
                            "Quantity to Reserve",
                            min_value=1,
                            max_value=max(1, int(chosen["quantity"])),
                            value=1,
                            step=1,
                        )
                    with col2:
                        prepay_choice = st.radio(
                            "Payment Preference (DEMO ONLY)",
                            options=["Pay at Pharmacy", "Demo Prepaid"],
                            horizontal=True,
                        )
                    notes = st.text_input("Pickup Note (Optional)", placeholder="e.g., Will collect around 6:30 PM")
                    st.info(
                        "Demo Prepayment Note: 'Demo Prepaid' simulates an offline prepayment marker for hackathon demonstration only. "
                        "No real payment is processed and no card or bank details are collected or stored."
                    )
                    est_total = float(chosen["price"]) * int(qty)
                    st.markdown(f"**Estimated Total:** {format_inr(est_total)}")
                    submitted = st.form_submit_button("Submit Reservation Request", type="primary", width="stretch")

                if submitted:
                    ok, msg, _ = create_reservation(
                        customer_id=user["user_id"],
                        pharmacy_id=selected_ph_id,
                        inventory_id=selected_inv_id,
                        quantity=int(qty),
                        prepayment_mode=prepay_choice,
                        notes=notes,
                    )
                    if ok:
                        st.session_state.pop("reserve_pharmacy_id", None)
                        st.session_state.pop("reserve_inventory_id", None)
                        st.success(msg)
                        st.rerun()
                    else:
                        st.error(msg)

    with tab_track:
        rows = get_customer_reservations(user["user_id"])
        status_filter = st.selectbox("Filter by Status", options=["All", *RESERVATION_STATUSES])
        filtered = [r for r in rows if status_filter == "All" or r["status"] == status_filter]

        if not filtered:
            st.info("No reservations found for the selected filter.")
            return

        table_df = pd.DataFrame([
            {
                "ID": f"#{r['reservation_id']}",
                "Medicine": f"{r['medicine_name']} ({r['strength']} · {r['dosage_form']})",
                "Pharmacy": r["pharmacy_name"],
                "Qty": r["quantity"],
                "Total": format_inr(r["total_amount"]),
                "Prepayment": r["prepayment_status"],
                "Status": r["status"],
                "Requested": format_timestamp_short(r["created_at"]),
            }
            for r in filtered
        ])
        st.dataframe(table_df, width="stretch", hide_index=True)

        st.markdown("#### Reservation Details & Actions")
        for r in filtered:
            demo_tag = " `[DEMO DATA]`" if r["is_demo_data"] else ""
            with st.expander(
                f"Reservation #{r['reservation_id']} — {r['medicine_name']} {r['strength']} · Status: {r['status']}{demo_tag}"
            ):
                c1, c2 = st.columns([3, 1])
                with c1:
                    st.write(f"**Pharmacy:** {r['pharmacy_name']} ({r['contact_number']})")
                    st.write(f"**Address:** {r['pharmacy_address']}")
                    st.write(
                        f"**Item:** {r['medicine_name']} · {r['strength']} · {r['dosage_form']} | "
                        f"Qty: {r['quantity']} | Total: {format_inr(r['total_amount'])}"
                    )
                    st.write(f"**Prepayment:** {r['prepayment_status']} {r['prepayment_ref']}")
                    if r["notes"]:
                        st.write(f"**Notes:** {r['notes']}")
                    st.caption(f"Created: {format_timestamp_short(r['created_at'])} | Updated: {format_timestamp_short(r['updated_at'])}")
                with c2:
                    if r["status"] in ("Pending", "Accepted"):
                        if st.button("Cancel Reservation", key=f"cust_cancel_{r['reservation_id']}", width="stretch"):
                            ok, msg = cancel_customer_reservation(user["user_id"], r["reservation_id"])
                            if ok:
                                st.success(msg)
                                st.rerun()
                            else:
                                st.error(msg)
