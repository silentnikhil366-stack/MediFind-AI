"""Admin Customer Management module."""

from pathlib import Path
from typing import Any, Optional, Tuple

import pandas as pd
import streamlit as st

from authentication.security import sanitize_user_for_display
from database.db import fetch_all, fetch_one, transaction
from utils.helpers import format_inr, format_timestamp_short, log_activity
from utils.ui_components import render_section_header


def set_customer_active_status(
    admin_user: dict[str, Any],
    customer_id: int,
    is_active: bool,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, str]:
    """Activate or deactivate a customer account with mandatory audit logging."""
    if admin_user.get("role") != "admin":
        return False, "Unauthorized: admin role required."

    cust = fetch_one(
        "SELECT user_id, full_name, mobile, role, is_active FROM Users WHERE user_id = ? AND role = 'customer'",
        (customer_id,),
        db_path=db_path,
    )
    if cust is None:
        return False, "Customer account not found."

    new_val = 1 if is_active else 0
    with transaction(db_path) as conn:
        conn.execute(
            "UPDATE Users SET is_active = ?, updated_at = datetime('now', 'localtime') WHERE user_id = ?",
            (new_val, customer_id),
        )

    act_type = "Account Activation" if is_active else "Account Deactivation"
    state_lbl = "activated" if is_active else "deactivated"
    log_activity(
        actor_id=admin_user["user_id"],
        actor_role="admin",
        actor_name=admin_user["full_name"],
        activity_type=act_type,
        description=f"Admin {state_lbl} customer account '{cust['full_name']}' (ID #{customer_id}).",
        db_path=db_path,
    )
    return True, f"Customer account '{cust['full_name']}' {state_lbl}."


def render_customer_management(admin_user: dict[str, Any]) -> None:
    """Render Admin Customer search, profile inspection, reservation history, and activation controls."""
    render_section_header("👥 Customer Management", "Search customers, view account history, and activate or deactivate access.")
    search_q = st.text_input("Search Customers by Name or Mobile Number", placeholder="Type customer name or 10-digit mobile...")

    customers = fetch_all(
        """
        SELECT user_id, full_name, mobile, role, is_active, is_demo_data, created_at, updated_at
        FROM Users
        WHERE role = 'customer'
        ORDER BY created_at DESC, user_id DESC
        """
    )
    sanitized_customers = [sanitize_user_for_display(c) for c in customers]
    if search_q.strip():
        q = search_q.strip().lower()
        sanitized_customers = [
            c for c in sanitized_customers
            if q in c["full_name"].lower() or q in c["mobile"].lower()
        ]

    if not sanitized_customers:
        st.info("No matching customers found.")
        return

    df = pd.DataFrame([
        {
            "ID": c["user_id"],
            "Full Name": c["full_name"],
            "Mobile": c["mobile"],
            "Status": "Active" if c["is_active"] else "Deactivated",
            "Registered": format_timestamp_short(c["created_at"]),
            "Data Tag": "DEMO DATA" if c["is_demo_data"] else "Live User",
        }
        for c in sanitized_customers
    ])
    st.dataframe(df, width="stretch", hide_index=True)

    st.markdown("#### Inspect Customer Profile & Account Control")
    cust_map = {c["user_id"]: c for c in sanitized_customers}
    selected_id = st.selectbox(
        "Select Customer",
        options=list(cust_map.keys()),
        format_func=lambda cid: f"{cust_map[cid]['full_name']} ({cust_map[cid]['mobile']}) — {'Active' if cust_map[cid]['is_active'] else 'Inactive'}",
    )
    sel = cust_map[selected_id]

    col_info, col_ctrl = st.columns([2, 1])
    with col_info:
        st.write(f"**Name:** {sel['full_name']}")
        st.write(f"**Mobile:** `{sel['mobile']}`")
        st.write(f"**Registered:** {format_timestamp_short(sel['created_at'])}")
        st.caption("Security note: Passwords and OTPs are hashed/transient and never visible to administrators.")

    with col_ctrl:
        if sel["is_active"]:
            confirm_deact = st.checkbox("Confirm deactivate account", key=f"adm_deact_chk_{sel['user_id']}")
            if st.button("Deactivate Account", disabled=not confirm_deact, width="stretch"):
                ok, msg = set_customer_active_status(admin_user, sel["user_id"], False)
                if ok:
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)
        else:
            if st.button("Activate Account", type="primary", width="stretch"):
                ok, msg = set_customer_active_status(admin_user, sel["user_id"], True)
                if ok:
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)

    res_history = fetch_all(
        """
        SELECT
            r.reservation_id AS ID,
            p.name AS Pharmacy,
            m.name AS med_name,
            m.strength AS med_strength,
            ri.quantity AS Qty,
            r.total_amount AS Total,
            r.status AS Status,
            r.created_at AS Date
        FROM Reservations r
        INNER JOIN Pharmacies p ON p.pharmacy_id = r.pharmacy_id
        INNER JOIN Reservation_Items ri ON ri.reservation_id = r.reservation_id
        INNER JOIN Medicines m ON m.medicine_id = ri.medicine_id
        WHERE r.customer_id = ?
        ORDER BY r.created_at DESC
        """,
        (sel["user_id"],),
    )
    for r in res_history:
        r["Medicine"] = f"{r.pop('med_name', '')} {r.pop('med_strength', '')}".strip()
    st.markdown("##### Customer Reservation History")
    if not res_history:
        st.info("This customer has no reservations yet.")
    else:
        res_df = pd.DataFrame(res_history)
        res_df["Total"] = res_df["Total"].apply(format_inr)
        res_df["Date"] = res_df["Date"].apply(format_timestamp_short)
        st.dataframe(res_df, width="stretch", hide_index=True)
