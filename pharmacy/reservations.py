"""Pharmacy Owner reservation fulfillment with atomic stock protection."""

from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional, Tuple

import pandas as pd
import streamlit as st

from customer.reservations import RESERVATION_POLICY_TEXT, _format_pickup_display, auto_cancel_overdue_reservations
from database.db import fetch_all, fetch_one, transaction
from pharmacy.inventory import _record_stock_history_conn
from pharmacy.profile import render_pharmacy_selector
from utils.helpers import format_inr, format_timestamp_short, log_activity
from utils.ui_components import render_callout, render_section_header


def update_owner_reservation_status(
    owner_id: int,
    owner_name: str,
    reservation_id: int,
    new_status: str,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, str]:
    """Transition a customer reservation safely with transactional stock validation."""
    allowed_targets = {"Accepted", "Rejected", "Ready for Pickup", "Completed"}
    if new_status not in allowed_targets:
        return False, "Unsupported reservation transition."

    with transaction(db_path) as conn:
        res = conn.execute(
            """
            SELECT r.*, p.owner_id, p.name AS pharmacy_name
            FROM Reservations r
            INNER JOIN Pharmacies p ON p.pharmacy_id = r.pharmacy_id
            WHERE r.reservation_id = ?
            """,
            (reservation_id,),
        ).fetchone()
        if res is None or res["owner_id"] != owner_id:
            return False, "Unauthorized or reservation not found."

        cur_status = res["status"]
        valid_transitions = {
            "Pending": {"Accepted", "Rejected"},
            "Accepted": {"Ready for Pickup", "Completed", "Rejected"},
            "Ready for Pickup": {"Completed", "Rejected"},
        }
        if new_status not in valid_transitions.get(cur_status, set()):
            return False, f"Cannot change status from '{cur_status}' to '{new_status}'."

        items = conn.execute(
            "SELECT * FROM Reservation_Items WHERE reservation_id = ?",
            (reservation_id,),
        ).fetchall()

        pickup_tm = str(res["pickup_time"] if "pickup_time" in res.keys() else "").strip()
        if pickup_tm and new_status in ("Accepted", "Ready for Pickup", "Completed"):
            if pickup_tm[:16] < datetime.now().strftime("%Y-%m-%d %H:%M"):
                if cur_status in ("Accepted", "Ready for Pickup"):
                    for item in items:
                        inv = conn.execute("SELECT quantity FROM Inventory WHERE inventory_id = ?", (item["inventory_id"],)).fetchone()
                        if inv is not None:
                            cur_q = int(inv["quantity"])
                            after_q = cur_q + int(item["quantity"])
                            conn.execute(
                                "UPDATE Inventory SET quantity = ?, updated_at = datetime('now', 'localtime') WHERE inventory_id = ?",
                                (after_q, item["inventory_id"]),
                            )
                            _record_stock_history_conn(
                                conn,
                                int(res["pharmacy_id"]),
                                int(item["inventory_id"]),
                                int(item["medicine_id"]),
                                "Pickup Time Expired Cancel",
                                cur_q,
                                after_q,
                                f"Missed pickup after {pickup_tm} (50% advance not returned)",
                                owner_id,
                                owner_name,
                            )
                late_note = f"{res['notes'] or ''} [Auto-cancelled: Pick-up time ({pickup_tm}) passed — paid half amount not returned]".strip()
                conn.execute(
                    "UPDATE Reservations SET status = 'Cancelled', forfeit_on_late = 1, notes = ?, updated_at = datetime('now', 'localtime') WHERE reservation_id = ?",
                    (late_note, reservation_id),
                )
                return False, f"Reservation #{reservation_id} passed pickup timing ({pickup_tm}) — cancelled automatically and paid half amount is NOT returned."

        if cur_status == "Pending" and new_status == "Accepted":
            for item in items:
                inv = conn.execute(
                    "SELECT quantity FROM Inventory WHERE inventory_id = ?",
                    (item["inventory_id"],),
                ).fetchone()
                if inv is None or int(inv["quantity"]) < int(item["quantity"]):
                    avail = int(inv["quantity"]) if inv else 0
                    return (
                        False,
                        f"Insufficient stock to accept reservation #{reservation_id}: "
                        f"requested {item['quantity']}, available {avail}.",
                    )
            for item in items:
                cur_q = int(
                    conn.execute("SELECT quantity FROM Inventory WHERE inventory_id = ?", (item["inventory_id"],)).fetchone()["quantity"]
                )
                after_q = cur_q - int(item["quantity"])
                conn.execute(
                    """
                    UPDATE Inventory
                    SET quantity = ?, updated_at = datetime('now', 'localtime')
                    WHERE inventory_id = ?
                    """,
                    (after_q, item["inventory_id"]),
                )
                _record_stock_history_conn(
                    conn,
                    int(res["pharmacy_id"]),
                    int(item["inventory_id"]),
                    int(item["medicine_id"]),
                    "Reservation Hold",
                    cur_q,
                    after_q,
                    f"Reservation #{reservation_id}",
                    owner_id,
                    owner_name,
                )

        elif cur_status in ("Accepted", "Ready for Pickup") and new_status == "Rejected":
            # Restore reserved stock atomically if an already-accepted order is rejected
            for item in items:
                cur_q = int(
                    conn.execute("SELECT quantity FROM Inventory WHERE inventory_id = ?", (item["inventory_id"],)).fetchone()["quantity"]
                )
                after_q = cur_q + int(item["quantity"])
                conn.execute(
                    """
                    UPDATE Inventory
                    SET quantity = ?, updated_at = datetime('now', 'localtime')
                    WHERE inventory_id = ?
                    """,
                    (after_q, item["inventory_id"]),
                )
                _record_stock_history_conn(
                    conn,
                    int(res["pharmacy_id"]),
                    int(item["inventory_id"]),
                    int(item["medicine_id"]),
                    "Reservation Released",
                    cur_q,
                    after_q,
                    f"Rejected Reservation #{reservation_id}",
                    owner_id,
                    owner_name,
                )

        elif cur_status in ("Accepted", "Ready for Pickup") and new_status == "Completed":
            today_str = date.today().strftime("%Y-%m-%d")
            cust_row = conn.execute("SELECT full_name FROM Users WHERE user_id = ?", (res["customer_id"],)).fetchone()
            cust_name = cust_row["full_name"] if cust_row else "Customer Pickup"
            inv_no = f"INV-RES-{reservation_id:04d}"
            for item in items:
                total_amt = round(float(item["unit_price"]) * int(item["quantity"]), 2)
                cur_s = conn.execute(
                    """
                    INSERT INTO Sales (
                        invoice_number, pharmacy_id, inventory_id, medicine_id,
                        quantity_sold, unit_price, discount_percent, discount_amount,
                        net_amount, total_amount, customer_name, sale_date, recorded_by, is_demo_data
                    )
                    VALUES (?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?, ?, ?, 0)
                    """,
                    (
                        inv_no,
                        res["pharmacy_id"],
                        item["inventory_id"],
                        item["medicine_id"],
                        item["quantity"],
                        item["unit_price"],
                        total_amt,
                        total_amt,
                        cust_name,
                        today_str,
                        owner_id,
                    ),
                )
                sale_id = int(cur_s.lastrowid)
                med_r = conn.execute("SELECT name, strength, dosage_form FROM Medicines WHERE medicine_id = ?", (item["medicine_id"],)).fetchone()
                inv_r = conn.execute("SELECT batch_number FROM Inventory WHERE inventory_id = ?", (item["inventory_id"],)).fetchone()
                med_lbl = f"{med_r['name']} ({med_r['strength']} · {med_r['dosage_form']})" if med_r else f"Med #{item['medicine_id']}"
                conn.execute(
                    """
                    INSERT INTO Sales_Details (sale_id, inventory_id, medicine_id, medicine_label, batch_number, quantity, unit_price, line_total)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (sale_id, item["inventory_id"], item["medicine_id"], med_lbl, inv_r["batch_number"] if inv_r else "", item["quantity"], item["unit_price"], total_amt),
                )

        conn.execute(
            """
            UPDATE Reservations
            SET status = ?, updated_at = datetime('now', 'localtime')
            WHERE reservation_id = ?
            """,
            (new_status, reservation_id),
        )

    activity_map = {
        "Accepted": "Reservations Accepted",
        "Rejected": "Reservations Rejected",
        "Ready for Pickup": "Reservation Ready",
        "Completed": "Reservation Completed",
    }
    log_activity(
        actor_id=owner_id,
        actor_role="pharmacy_owner",
        actor_name=owner_name,
        pharmacy_id=res["pharmacy_id"],
        activity_type=activity_map[new_status],
        description=f"Reservation #{reservation_id} at {res['pharmacy_name']} marked as '{new_status}'.",
        db_path=db_path,
    )
    return True, f"Reservation #{reservation_id} updated to '{new_status}'."


def expire_stale_reservations(
    owner_id: int,
    owner_name: str,
    pharmacy_id: int,
    expiry_hours: int = 24,
    db_path: Optional[str | Path] = None,
) -> Tuple[int, str]:
    """Cancel expired uncollected reservations (> expiry_hours) and automatically release any held stock."""
    ph = fetch_one("SELECT owner_id, name FROM Pharmacies WHERE pharmacy_id = ?", (pharmacy_id,), db_path=db_path)
    if ph is None or ph["owner_id"] != owner_id:
        return 0, "Unauthorized pharmacy access."

    from datetime import datetime as _dt, timedelta as _td

    cutoff_str = (_dt.now() - _td(hours=int(expiry_hours))).strftime("%Y-%m-%d %H:%M:%S")
    released_count = 0
    with transaction(db_path) as conn:
        stale_rows = conn.execute(
            """
            SELECT reservation_id, status, notes
            FROM Reservations
            WHERE pharmacy_id = ?
              AND status IN ('Pending', 'Accepted', 'Ready for Pickup')
              AND updated_at <= ?
            """,
            (pharmacy_id, cutoff_str),
        ).fetchall()

        for sr in stale_rows:
            rid = int(sr["reservation_id"])
            if sr["status"] in ("Accepted", "Ready for Pickup"):
                items = conn.execute("SELECT * FROM Reservation_Items WHERE reservation_id = ?", (rid,)).fetchall()
                for item in items:
                    inv = conn.execute("SELECT quantity FROM Inventory WHERE inventory_id = ?", (item["inventory_id"],)).fetchone()
                    if inv is not None:
                        cur_q = int(inv["quantity"])
                        after_q = cur_q + int(item["quantity"])
                        conn.execute(
                            "UPDATE Inventory SET quantity = ?, updated_at = datetime('now', 'localtime') WHERE inventory_id = ?",
                            (after_q, item["inventory_id"]),
                        )
                        _record_stock_history_conn(
                            conn,
                            pharmacy_id,
                            int(item["inventory_id"]),
                            int(item["medicine_id"]),
                            "Reservation Expired Release",
                            cur_q,
                            after_q,
                            f"Expired Reservation #{rid}",
                            owner_id,
                            owner_name,
                        )
            new_note = f"{sr['notes'] or ''} [Auto-expired & released]".strip()
            conn.execute(
                """
                UPDATE Reservations
                SET status = 'Cancelled', notes = ?, updated_at = datetime('now', 'localtime')
                WHERE reservation_id = ?
                """,
                (new_note, rid),
            )
            released_count += 1

    if released_count > 0:
        log_activity(
            actor_id=owner_id,
            actor_role="pharmacy_owner",
            actor_name=owner_name,
            pharmacy_id=pharmacy_id,
            activity_type="Reservations Expired",
            description=f"Released {released_count} overdue reservation(s) older than {expiry_hours}h and restored stock.",
            db_path=db_path,
        )
    return released_count, f"Processed {released_count} expired reservation(s)."


def get_owner_reservations(pharmacy_id: int, db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    """Fetch all reservations for an owner's pharmacy after auto-cancelling missed-pickup reservations."""
    auto_cancel_overdue_reservations(pharmacy_id=pharmacy_id, db_path=db_path)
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
            u.full_name AS customer_name,
            u.mobile AS customer_mobile,
            p.contact_number AS pharmacy_contact,
            ou.mobile AS owner_mobile,
            ri.quantity,
            ri.unit_price,
            i.quantity AS current_stock,
            m.name AS medicine_name,
            m.strength,
            m.dosage_form
        FROM Reservations r
        INNER JOIN Users u ON u.user_id = r.customer_id
        INNER JOIN Pharmacies p ON p.pharmacy_id = r.pharmacy_id
        INNER JOIN Users ou ON ou.user_id = p.owner_id
        INNER JOIN Reservation_Items ri ON ri.reservation_id = r.reservation_id
        INNER JOIN Inventory i ON i.inventory_id = ri.inventory_id
        INNER JOIN Medicines m ON m.medicine_id = ri.medicine_id
        WHERE r.pharmacy_id = ?
        ORDER BY r.created_at DESC, r.reservation_id DESC
        """,
        (pharmacy_id,),
        db_path=db_path,
    )


def render_owner_reservations(user: dict[str, Any]) -> None:
    """Render Pharmacy Owner reservation queue with Medicine Name, Qty, Price, Pickup Timing, Half-Amount Paid & Owner Number."""
    render_section_header(
        "📥 Customer Reservations Queue",
        "Verify 50% advance deposits on your Owner Number, enforce pickup timings, and process orders cleanly.",
    )
    pharmacy = render_pharmacy_selector(user["user_id"])
    if pharmacy is None:
        st.warning("Register a pharmacy first.")
        return

    store_owner_no = str(user.get("mobile") or pharmacy.get("contact_number") or "").strip()
    render_callout(
        f"{RESERVATION_POLICY_TEXT} Owner Payment / Contact Number for {pharmacy['name']}: {store_owner_no}",
        kind="warning",
        title="Pickup Timing & 50% Non-Refundable Reservation Policy",
    )

    rows = get_owner_reservations(pharmacy["pharmacy_id"])
    if not rows:
        st.info(f"No reservations received yet for {pharmacy['name']}.")
        return

    r1, r2 = st.columns([2.2, 1.2], vertical_alignment="bottom")
    with r1:
        status_filter = st.selectbox(
            "Filter Status",
            options=["All", "Pending", "Accepted", "Ready for Pickup", "Completed", "Rejected", "Cancelled"],
        )
    with r2:
        if st.button("⏱️ Release Expired Holds (>24h)", key="rel_expired_holds_btn", type="secondary", width="stretch"):
            rel_cnt, rel_msg = expire_stale_reservations(user["user_id"], user["full_name"], pharmacy["pharmacy_id"])
            st.info(rel_msg)
            if rel_cnt > 0:
                st.rerun()
    filtered = [r for r in rows if status_filter == "All" or r["status"] == status_filter]
    if not filtered:
        st.info("No reservations match the selected filter.")
        return

    df = pd.DataFrame([
        {
            "ID": f"#{r['reservation_id']}",
            "Customer": r["customer_name"],
            "Medicine Name": f"{r['medicine_name']} ({r['strength']})",
            "Qty": r["quantity"],
            "Price": format_inr(r["total_amount"]),
            "Half Paid (50%)": format_inr(
                float(r.get("deposit_paid") or (float(r["total_amount"]) * 0.5 if r["prepayment_status"] == "Demo Prepaid" else 0.0))
            ),
            "Owner No.": r.get("owner_payment_number") or store_owner_no,
            "Pickup Timing": _format_pickup_display(r.get("pickup_time") or ""),
            "Status": r["status"],
        }
        for r in filtered
    ])
    st.dataframe(df, width="stretch", hide_index=True)

    st.markdown("#### Process Reservations")
    for r in filtered:
        dep_paid = float(r.get("deposit_paid") or (float(r["total_amount"]) * 0.5 if r["prepayment_status"] == "Demo Prepaid" else 0.0))
        bal_due = round(max(0.0, float(r["total_amount"]) - dep_paid), 2)
        owner_no = r.get("owner_payment_number") or store_owner_no
        with st.expander(
            f"#{r['reservation_id']} · {r['customer_name']} — {r['medicine_name']} {r['strength']} (Qty {r['quantity']}) · {r['status']}",
            expanded=(r["status"] == "Pending"),
        ):
            st.write(f"**Customer:** {r['customer_name']} (`{r['customer_mobile']}`)")
            st.write(
                f"**Medicine Name:** {r['medicine_name']} · {r['strength']} · {r['dosage_form']} | "
                f"**Quantity:** {r['quantity']} | **Recorded Stock:** {r['current_stock']}"
            )
            st.write(
                f"**Total Price:** {format_inr(r['total_amount'])} | "
                f"**Half Amount Paid (50%):** {format_inr(dep_paid)} | "
                f"**Balance at Pickup:** {format_inr(bal_due)}"
            )
            st.write(
                f"**Owner Payment Number:** `{owner_no}` | "
                f"**Pickup Timing Deadline:** {_format_pickup_display(r.get('pickup_time') or '')} | "
                f"**Prepayment:** {r['prepayment_status']} {r['prepayment_ref']}"
            )
            st.warning(
                "Policy: If the customer arrives after the scheduled pickup timing, the reservation is cancelled automatically and the paid half amount is NOT returned."
            )
            if r["notes"]:
                st.write(f"**Customer Note:** {r['notes']}")

            btn_cols = st.columns(4)
            if r["status"] == "Pending":
                with btn_cols[0]:
                    if st.button("Accept & Hold Stock", key=f"acc_{r['reservation_id']}", type="primary", width="stretch"):
                        ok, msg = update_owner_reservation_status(user["user_id"], user["full_name"], r["reservation_id"], "Accepted")
                        if ok:
                            st.success(msg)
                            st.rerun()
                        else:
                            st.error(msg)
                with btn_cols[1]:
                    if st.button("Reject", key=f"rej_{r['reservation_id']}", width="stretch"):
                        ok, msg = update_owner_reservation_status(user["user_id"], user["full_name"], r["reservation_id"], "Rejected")
                        if ok:
                            st.success(msg)
                            st.rerun()
                        else:
                            st.error(msg)
            elif r["status"] == "Accepted":
                with btn_cols[0]:
                    if st.button("Mark Ready for Pickup", key=f"rdy_{r['reservation_id']}", type="primary", width="stretch"):
                        ok, msg = update_owner_reservation_status(user["user_id"], user["full_name"], r["reservation_id"], "Ready for Pickup")
                        if ok:
                            st.success(msg)
                            st.rerun()
                        else:
                            st.error(msg)
                with btn_cols[1]:
                    if st.button("Mark Collected / Completed", key=f"cmp1_{r['reservation_id']}", width="stretch"):
                        ok, msg = update_owner_reservation_status(user["user_id"], user["full_name"], r["reservation_id"], "Completed")
                        if ok:
                            st.success(msg)
                            st.rerun()
                        else:
                            st.error(msg)
            elif r["status"] == "Ready for Pickup":
                with btn_cols[0]:
                    if st.button("Mark Collected / Completed", key=f"cmp2_{r['reservation_id']}", type="primary", width="stretch"):
                        ok, msg = update_owner_reservation_status(user["user_id"], user["full_name"], r["reservation_id"], "Completed")
                        if ok:
                            st.success(msg)
                            st.rerun()
                        else:
                            st.error(msg)
