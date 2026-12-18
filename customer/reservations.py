"""Customer medicine reservation workflow and demo prepayment."""

from datetime import date, datetime, timedelta
from pathlib import Path
import secrets
from typing import Any, Optional, Tuple

import pandas as pd
import streamlit as st

from authentication.api_client import api_request
from database.db import fetch_all, fetch_one, transaction
from utils.helpers import format_inr, format_timestamp_short, log_activity
from utils.ui_components import render_callout, render_section_header

RESERVATION_POLICY_TEXT = (
    "Reservation Policy: Pay 50% (half amount) of the medicine rate to the Pharmacy Owner number before pickup. "
    "If you do not pick up the medicine by your scheduled pickup timing (picking up after that time), the reservation "
    "will be automatically CANCELLED and the paid half amount is NOT returned."
)

RESERVATION_STATUSES = [
    "Pending",
    "Accepted",
    "Rejected",
    "Ready for Pickup",
    "Completed",
    "Cancelled",
]


def _normalize_pickup_time(pickup_time: str = "") -> Tuple[bool, str]:
    """Validate optional 'YYYY-MM-DD HH:MM' pickup timing or default to +2 hours from now."""
    raw = (pickup_time or "").strip()
    if not raw:
        return True, (datetime.now() + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M")
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            dt = datetime.strptime(raw[:len("2026-12-18 18:30:00")], fmt)
            return True, dt.strftime("%Y-%m-%d %H:%M")
        except ValueError:
            continue
    return False, "Invalid pickup timing format. Use YYYY-MM-DD HH:MM."


def _format_pickup_display(pickup_time: str) -> str:
    raw = (pickup_time or "").strip()
    if not raw:
        return "Not scheduled"
    try:
        return datetime.strptime(raw[:16], "%Y-%m-%d %H:%M").strftime("%d %b %Y, %I:%M %p")
    except ValueError:
        return raw


def auto_cancel_overdue_reservations(
    pharmacy_id: Optional[int] = None,
    customer_id: Optional[int] = None,
    db_path: Optional[str | Path] = None,
) -> int:
    """Automatically cancel reservations whose scheduled pickup time has passed and release held stock (50% deposit non-refundable)."""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    clauses = [
        "status IN ('Pending', 'Accepted', 'Ready for Pickup')",
        "TRIM(COALESCE(pickup_time, '')) <> ''",
        "substr(pickup_time, 1, 16) < ?",
    ]
    params: list[Any] = [now_str]
    if pharmacy_id is not None:
        clauses.append("pharmacy_id = ?")
        params.append(int(pharmacy_id))
    if customer_id is not None:
        clauses.append("customer_id = ?")
        params.append(int(customer_id))

    where_sql = " AND ".join(clauses)
    cancelled = 0
    logged_events: list[tuple[int, int, str, str]] = []

    with transaction(db_path) as conn:
        overdue = conn.execute(
            f"SELECT reservation_id, customer_id, pharmacy_id, status, pickup_time, deposit_paid, notes FROM Reservations WHERE {where_sql}",
            tuple(params),
        ).fetchall()

        for row in overdue:
            rid = int(row["reservation_id"])
            if row["status"] in ("Accepted", "Ready for Pickup"):
                items = conn.execute(
                    "SELECT inventory_id, medicine_id, quantity FROM Reservation_Items WHERE reservation_id = ?",
                    (rid,),
                ).fetchall()
                for item in items:
                    inv = conn.execute("SELECT quantity FROM Inventory WHERE inventory_id = ?", (item["inventory_id"],)).fetchone()
                    if inv is not None:
                        before_q = int(inv["quantity"])
                        after_q = before_q + int(item["quantity"])
                        conn.execute(
                            "UPDATE Inventory SET quantity = ?, updated_at = datetime('now', 'localtime') WHERE inventory_id = ?",
                            (after_q, item["inventory_id"]),
                        )
                        conn.execute(
                            """
                            INSERT INTO Stock_History (
                                pharmacy_id, inventory_id, medicine_id, change_type,
                                quantity_change, quantity_before, quantity_after, reference_note, actor_id, actor_name
                            )
                            VALUES (?, ?, ?, 'Pickup Time Expired Cancel', ?, ?, ?, ?, NULL, 'System')
                            """,
                            (
                                row["pharmacy_id"],
                                item["inventory_id"],
                                item["medicine_id"],
                                int(item["quantity"]),
                                before_q,
                                after_q,
                                f"Missed pickup after {row['pickup_time']} (50% advance not returned)",
                            ),
                        )

            existing_note = (row["notes"] or "").strip()
            forfeit_note = (
                f"[Auto-cancelled: Pick-up time ({row['pickup_time']}) passed — paid 50% amount ({format_inr(row['deposit_paid'])}) is not returned]"
            )
            new_note = f"{existing_note} {forfeit_note}".strip()
            conn.execute(
                """
                UPDATE Reservations
                SET status = 'Cancelled', forfeit_on_late = 1, notes = ?, updated_at = datetime('now', 'localtime')
                WHERE reservation_id = ?
                """,
                (new_note, rid),
            )
            cancelled += 1
            logged_events.append((int(row["customer_id"]), int(row["pharmacy_id"]), str(row["pickup_time"]), str(rid)))

    for cid, pid, p_tm, rid_s in logged_events:
        log_activity(
            actor_id=cid,
            actor_role="system",
            actor_name="Reservation Policy Engine",
            pharmacy_id=pid,
            activity_type="Reservation Missed Pickup",
            description=f"Reservation #{rid_s} auto-cancelled after pickup time ({p_tm}); 50% deposit forfeited.",
            db_path=db_path,
        )
    return cancelled


def create_reservation(
    customer_id: int,
    pharmacy_id: int,
    inventory_id: int,
    quantity: int,
    prepayment_mode: str = "Pay at Pharmacy",
    notes: str = "",
    pickup_time: str = "",
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, str, Optional[int]]:
    """Create a medicine reservation with 50% advance rate breakdown, owner number, pickup timing & stock validation."""
    try:
        qty = int(quantity)
    except (TypeError, ValueError):
        return False, "Quantity must be a positive whole number.", None
    if qty <= 0:
        return False, "Requested quantity must be at least 1.", None

    ok_pt, clean_pickup_time = _normalize_pickup_time(pickup_time)
    if not ok_pt:
        return False, clean_pickup_time, None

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
                p.contact_number AS pharmacy_contact,
                p.status AS pharmacy_status,
                u.is_active AS owner_active,
                u.mobile AS owner_mobile,
                u.full_name AS owner_name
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
        deposit_paid = round(total_amount * 0.5, 2) if prepay_status == "Demo Prepaid" else 0.0
        remaining_amount = round(total_amount - deposit_paid, 2)
        owner_pay_no = str(inv["owner_mobile"] or inv["pharmacy_contact"] or "").strip()

        cur = conn.execute(
            """
            INSERT INTO Reservations (
                customer_id, pharmacy_id, status, prepayment_status, prepayment_ref,
                total_amount, deposit_paid, remaining_amount, pickup_time, owner_payment_number,
                forfeit_on_late, notes, is_demo_data
            )
            VALUES (?, ?, 'Pending', ?, ?, ?, ?, ?, ?, ?, 1, ?, 0)
            """,
            (
                customer_id,
                pharmacy_id,
                prepay_status,
                prepay_ref,
                total_amount,
                deposit_paid,
                remaining_amount,
                clean_pickup_time,
                owner_pay_no,
                (notes or "").strip(),
            ),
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
            f"(Qty: {qty}, Total: {format_inr(total_amount)}, 50% Deposit: {format_inr(deposit_paid)}, Pickup: {clean_pickup_time}) "
            f"at {inv['pharmacy_name']} [Owner No: {owner_pay_no}]."
        ),
        db_path=db_path,
    )
    return (
        True,
        f"Reservation #{res_id} submitted! Half Amount: {format_inr(deposit_paid)} | "
        f"Owner No: {owner_pay_no} | Pickup by {_format_pickup_display(clean_pickup_time)}.",
        res_id,
    )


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
    """Fetch full reservation history (after auto-cancelling any missed-pickup reservations)."""
    auto_cancel_overdue_reservations(customer_id=customer_id, db_path=db_path)
    return fetch_all(
        """
        SELECT
            r.reservation_id,
            r.status,
            r.prepayment_status,
            r.prepayment_ref,
            r.total_amount,
            r.deposit_paid,
            r.remaining_amount,
            r.pickup_time,
            r.owner_payment_number,
            r.forfeit_on_late,
            r.notes,
            r.is_demo_data,
            r.created_at,
            r.updated_at,
            p.pharmacy_id,
            p.name AS pharmacy_name,
            p.address AS pharmacy_address,
            p.contact_number,
            u.full_name AS owner_name,
            u.mobile AS owner_mobile,
            ri.quantity,
            ri.unit_price,
            m.name AS medicine_name,
            m.strength,
            m.dosage_form
        FROM Reservations r
        INNER JOIN Pharmacies p ON p.pharmacy_id = r.pharmacy_id
        INNER JOIN Users u ON u.user_id = p.owner_id
        INNER JOIN Reservation_Items ri ON ri.reservation_id = r.reservation_id
        INNER JOIN Medicines m ON m.medicine_id = ri.medicine_id
        WHERE r.customer_id = ?
        ORDER BY r.created_at DESC, r.reservation_id DESC
        """,
        (customer_id,),
        db_path=db_path,
    )


def render_customer_reservations(user: dict[str, Any]) -> None:
    """Render My Reservations with Medicine Name, Quantity, Price, Timings, 50% Half-Rate Owner Payment & Late-Cancel Terms."""
    render_section_header(
        "📦 My Medicine Reservations",
        "Reserve medicines with quantity, price, pickup timings, and 50% advance payment to the pharmacy owner number.",
    )
    render_callout(
        RESERVATION_POLICY_TEXT,
        kind="danger",
        title="Important Pickup Timing & Non-Refundable Half-Amount Condition",
    )
    render_callout(
        "Medicine availability may change. Please confirm stock with the pharmacy before travelling.",
        kind="warning",
        title="Availability Notice",
    )

    res_flash = st.session_state.pop("cust_res_flash", None)
    if res_flash:
        kind, fmsg = res_flash
        (st.success if kind == "success" else st.error)(fmsg)

    tab_track, tab_new = st.tabs(["Track My Reservations", "New Reservation"])

    with tab_new:
        approved_pharmacies = fetch_all(
            """
            SELECT p.pharmacy_id, p.name, p.address, p.contact_number,
                   u.full_name AS owner_name, u.mobile AS owner_mobile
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
            ph_map = {p["pharmacy_id"]: p for p in approved_pharmacies}
            ph_options = {p["pharmacy_id"]: f"{p['name']} — {p['address']}" for p in approved_pharmacies}
            ph_ids = list(ph_options.keys())
            default_idx = ph_ids.index(default_ph_id) if default_ph_id in ph_ids else 0

            selected_ph_id = st.selectbox(
                "Select Participating Pharmacy",
                options=ph_ids,
                index=default_idx,
                format_func=lambda pid: ph_options[pid],
            )
            sel_ph = ph_map[selected_ph_id]
            owner_pay_no = str(sel_ph.get("owner_mobile") or sel_ph.get("contact_number") or "").strip()

            stock_items = fetch_all(
                """
                SELECT
                    i.inventory_id,
                    i.quantity,
                    i.price,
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
                    "Medicine Name (Strength & Form kept distinct)",
                    options=inv_ids,
                    index=inv_idx,
                    format_func=lambda iid: (
                        f"{inv_map[iid]['medicine_name']} ({inv_map[iid]['strength']} · {inv_map[iid]['dosage_form']}) "
                        f"— Rate: {format_inr(inv_map[iid]['price'])} | Stock: {inv_map[iid]['quantity']}"
                    ),
                )
                chosen = inv_map[selected_inv_id]
                default_pickup_dt = datetime.now() + timedelta(hours=2)

                with st.container(border=True):
                    col1, col2, col3 = st.columns([1.0, 1.0, 1.0])
                    with col1:
                        qty = st.number_input(
                            "Quantity to Reserve",
                            min_value=1,
                            max_value=max(1, int(chosen["quantity"])),
                            value=1,
                            step=1,
                            key="cust_res_qty",
                        )
                    with col2:
                        pickup_date = st.date_input(
                            "Pickup Date",
                            value=default_pickup_dt.date(),
                            min_value=date.today(),
                            key="cust_res_pickup_date",
                        )
                    with col3:
                        pickup_clock = st.time_input(
                            "Pickup Deadline Timing",
                            value=default_pickup_dt.time().replace(second=0, microsecond=0),
                            key="cust_res_pickup_time",
                        )

                    est_total = round(float(chosen["price"]) * int(qty), 2)
                    half_amount = round(est_total * 0.5, 2)
                    balance_due = round(est_total - half_amount, 2)
                    pickup_str = f"{pickup_date.strftime('%Y-%m-%d')} {pickup_clock.strftime('%H:%M')}"

                    prepay_choice = st.radio(
                        "Payment Option (DEMO ONLY)",
                        options=["Pay 50% Half Amount to Owner Number (DEMO Prepaid)", "Pay at Pharmacy"],
                        horizontal=True,
                        key="cust_res_prepay",
                    )

                    st.info(
                        f"**Medicine:** {chosen['medicine_name']} ({chosen['strength']} · {chosen['dosage_form']})  |  "
                        f"**Qty:** {int(qty)}  |  **Total Rate:** {format_inr(est_total)}  \n"
                        f"**Half Amount to Pay Now (50%):** {format_inr(half_amount)}  |  "
                        f"**Balance at Pickup:** {format_inr(balance_due)}  \n"
                        f"**Pharmacy Owner Number (Payment / Contact):** `{owner_pay_no}` ({sel_ph.get('owner_name', 'Pharmacy Owner')})  \n"
                        f"**Pickup Timing Deadline:** {_format_pickup_display(pickup_str)}"
                    )
                    st.warning(
                        "⚠️ Late-Pickup Condition: If you do not pick up before the scheduled pickup timing, "
                        "the reservation will be **automatically cancelled** and the **50% paid half amount will NOT be returned**."
                    )
                    notes = st.text_input("Pickup Note (Optional)", placeholder="e.g., Will collect before closing", key="cust_res_notes")
                    accept_terms = st.checkbox(
                        "I accept that picking up after the scheduled timing automatically cancels the reservation and forfeits the paid half amount.",
                        value=True,
                        key="cust_res_terms",
                    )
                    submitted = st.button("Submit Reservation & Pay 50% Advance (DEMO)", type="primary", width="stretch", key="cust_res_submit_btn")

                if submitted:
                    if not accept_terms:
                        st.error("Please accept the pickup timing and non-refundable 50% advance condition to proceed.")
                    elif datetime.strptime(pickup_str, "%Y-%m-%d %H:%M") <= datetime.now():
                        st.error("Please choose a future pickup date and timing.")
                    else:
                        api_prepay = "Demo Prepaid" if "Demo Prepaid" in prepay_choice else "Pay at Pharmacy"
                        cust_jwt = st.session_state.get("customer_jwt", "")
                        if cust_jwt:
                            rc, rdata = api_request(
                                "POST",
                                "/api/reservations",
                                payload={
                                    "pharmacy_id": selected_ph_id,
                                    "inventory_id": selected_inv_id,
                                    "quantity": int(qty),
                                    "prepayment_mode": api_prepay,
                                    "pickup_time": pickup_str,
                                    "notes": notes,
                                },
                                jwt_token=cust_jwt,
                            )
                            ok = rc in (200, 201)
                            msg = rdata.get("message", "Reservation updated.")
                        else:
                            ok, msg, _ = create_reservation(
                                customer_id=user["user_id"],
                                pharmacy_id=selected_ph_id,
                                inventory_id=selected_inv_id,
                                quantity=int(qty),
                                prepayment_mode=api_prepay,
                                pickup_time=pickup_str,
                                notes=notes,
                            )
                        if ok:
                            st.session_state.pop("reserve_pharmacy_id", None)
                            st.session_state.pop("reserve_inventory_id", None)
                            st.session_state["cust_res_flash"] = ("success", msg)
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
                "Medicine Name": f"{r['medicine_name']} ({r['strength']} · {r['dosage_form']})",
                "Qty": int(r["quantity"]),
                "Price": format_inr(r["total_amount"]),
                "Half Paid (50%)": format_inr(
                    float(r.get("deposit_paid") or (float(r["total_amount"]) * 0.5 if r["prepayment_status"] == "Demo Prepaid" else 0.0))
                ),
                "Owner No.": r.get("owner_payment_number") or r.get("owner_mobile") or r["contact_number"],
                "Pickup Timing": _format_pickup_display(r.get("pickup_time") or ""),
                "Status": r["status"],
            }
            for r in filtered
        ])
        st.dataframe(table_df, width="stretch", hide_index=True)

        st.markdown("#### Reservation Details & Actions")
        for r in filtered:
            demo_tag = " `[DEMO DATA]`" if r["is_demo_data"] else ""
            owner_num = r.get("owner_payment_number") or r.get("owner_mobile") or r["contact_number"]
            dep_paid = float(r.get("deposit_paid") or (float(r["total_amount"]) * 0.5 if r["prepayment_status"] == "Demo Prepaid" else 0.0))
            bal_due = round(max(0.0, float(r["total_amount"]) - dep_paid), 2)
            with st.expander(
                f"Reservation #{r['reservation_id']} — {r['medicine_name']} {r['strength']} · Qty {r['quantity']} · Status: {r['status']}{demo_tag}"
            ):
                c1, c2 = st.columns([3, 1])
                with c1:
                    st.write(f"**Pharmacy:** {r['pharmacy_name']} | **Owner Payment Number:** `{owner_num}`")
                    st.write(f"**Address:** {r['pharmacy_address']}")
                    st.write(
                        f"**Medicine Name:** {r['medicine_name']} · {r['strength']} · {r['dosage_form']} | "
                        f"**Qty:** {r['quantity']} | **Total Price:** {format_inr(r['total_amount'])}"
                    )
                    st.write(
                        f"**Half Amount Paid (50%):** {format_inr(dep_paid)} | "
                        f"**Remaining at Pickup:** {format_inr(bal_due)} | **Prepayment:** {r['prepayment_status']} {r['prepayment_ref']}"
                    )
                    st.write(f"**Pickup Timing Deadline:** {_format_pickup_display(r.get('pickup_time') or '')}")
                    st.warning("Condition: If picked up after the scheduled timing, the reservation cancels and the paid half amount is not returned.")
                    if r["notes"]:
                        st.write(f"**Notes:** {r['notes']}")
                    st.caption(f"Created: {format_timestamp_short(r['created_at'])} | Updated: {format_timestamp_short(r['updated_at'])}")
                with c2:
                    if r["status"] in ("Pending", "Accepted"):
                        if st.button("Cancel Reservation", key=f"cust_cancel_{r['reservation_id']}", width="stretch"):
                            cust_jwt = st.session_state.get("customer_jwt", "")
                            if cust_jwt:
                                dc, ddata = api_request(
                                    "DELETE",
                                    f"/api/reservations?reservation_id={r['reservation_id']}",
                                    jwt_token=cust_jwt,
                                )
                                ok = dc == 200
                                msg = ddata.get("message", "Reservation updated.")
                            else:
                                ok, msg = cancel_customer_reservation(user["user_id"], r["reservation_id"])
                            if ok:
                                st.success(msg)
                                st.rerun()
                            else:
                                st.error(msg)
