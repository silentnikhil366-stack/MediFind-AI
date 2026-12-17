"""Admin Pharmacy Management & Approval Workflows."""

from pathlib import Path
from typing import Any, Optional, Tuple

import pandas as pd
import streamlit as st

from database.db import fetch_all, fetch_one, transaction
from utils.helpers import format_inr, format_timestamp_short, log_activity
from utils.ui_components import render_section_header


def update_pharmacy_status(
    admin_user: dict[str, Any],
    pharmacy_id: int,
    new_status: str,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, str]:
    """Approve, Reject, Suspend, or Reactivate a pharmacy with audit logging."""
    if admin_user.get("role") != "admin":
        return False, "Unauthorized: admin access required."
    if new_status not in ("Pending", "Approved", "Rejected", "Suspended"):
        return False, "Invalid pharmacy status."

    ph = fetch_one("SELECT * FROM Pharmacies WHERE pharmacy_id = ?", (pharmacy_id,), db_path=db_path)
    if ph is None:
        return False, "Pharmacy not found."

    with transaction(db_path) as conn:
        conn.execute(
            """
            UPDATE Pharmacies
            SET status = ?, updated_at = datetime('now', 'localtime')
            WHERE pharmacy_id = ?
            """,
            (new_status, pharmacy_id),
        )

    act_map = {
        "Approved": "Pharmacy Approval",
        "Rejected": "Pharmacy Rejection",
        "Suspended": "Pharmacy Suspension",
        "Pending": "Pharmacy Status Update",
    }
    log_activity(
        actor_id=admin_user["user_id"],
        actor_role="admin",
        actor_name=admin_user["full_name"],
        pharmacy_id=pharmacy_id,
        activity_type=act_map[new_status],
        description=f"Admin set pharmacy '{ph['name']}' status from '{ph['status']}' to '{new_status}'.",
        db_path=db_path,
    )
    return True, f"Pharmacy '{ph['name']}' updated to '{new_status}'."


def set_owner_account_status(
    admin_user: dict[str, Any],
    owner_id: int,
    is_active: bool,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, str]:
    """Suspend or reactivate a pharmacy owner account."""
    if admin_user.get("role") != "admin":
        return False, "Unauthorized."
    owner = fetch_one(
        "SELECT user_id, full_name FROM Users WHERE user_id = ? AND role = 'pharmacy_owner'",
        (owner_id,),
        db_path=db_path,
    )
    if owner is None:
        return False, "Pharmacy owner not found."

    with transaction(db_path) as conn:
        conn.execute(
            "UPDATE Users SET is_active = ?, updated_at = datetime('now', 'localtime') WHERE user_id = ?",
            (1 if is_active else 0, owner_id),
        )

    log_activity(
        actor_id=admin_user["user_id"],
        actor_role="admin",
        actor_name=admin_user["full_name"],
        activity_type="Account Activation" if is_active else "Account Deactivation",
        description=f"Admin {'reactivated' if is_active else 'suspended'} pharmacy owner '{owner['full_name']}' (ID #{owner_id}).",
        db_path=db_path,
    )
    return True, f"Owner '{owner['full_name']}' {'reactivated' if is_active else 'suspended'}."


def render_pharmacy_management(admin_user: dict[str, Any]) -> None:
    """Render Admin Pharmacy approval, suspension, owner inspection, and stock viewer."""
    render_section_header("🏥 Pharmacy Management & Approvals", "Verify pharmacy applications, manage owner access, and inspect recorded shelf stock.")

    c_f1, c_f2 = st.columns([2, 1])
    with c_f1:
        search_q = st.text_input("Search Pharmacies (Name, City, Owner)", placeholder="Search pharmacy or owner name...")
    with c_f2:
        status_filter = st.selectbox("Filter by Status", options=["All", "Pending", "Approved", "Suspended", "Rejected"])

    pharmacies = fetch_all(
        """
        SELECT
            p.*,
            u.full_name AS owner_name,
            u.mobile AS owner_mobile,
            u.is_active AS owner_active,
            (SELECT COUNT(*) FROM Inventory i WHERE i.pharmacy_id = p.pharmacy_id) AS sku_count,
            (SELECT COALESCE(SUM(i.quantity), 0) FROM Inventory i WHERE i.pharmacy_id = p.pharmacy_id) AS total_units,
            (SELECT MAX(i.updated_at) FROM Inventory i WHERE i.pharmacy_id = p.pharmacy_id) AS last_inv_update
        FROM Pharmacies p
        INNER JOIN Users u ON u.user_id = p.owner_id
        ORDER BY CASE p.status WHEN 'Pending' THEN 0 WHEN 'Approved' THEN 1 ELSE 2 END, p.created_at DESC
        """
    )

    if status_filter != "All":
        pharmacies = [p for p in pharmacies if p["status"] == status_filter]
    if search_q.strip():
        q = search_q.strip().lower()
        pharmacies = [
            p for p in pharmacies
            if q in p["name"].lower() or q in p["owner_name"].lower() or q in p["address"].lower()
        ]

    if not pharmacies:
        st.info("No pharmacies match the current filter.")
        return

    df = pd.DataFrame([
        {
            "ID": p["pharmacy_id"],
            "Pharmacy Name": p["name"],
            "Owner": p["owner_name"],
            "Contact": p["contact_number"],
            "Status": p["status"],
            "Owner Active": "Yes" if p["owner_active"] else "Suspended",
            "SKUs": p["sku_count"],
            "Total Units": p["total_units"],
            "Last Inv Update": format_timestamp_short(p["last_inv_update"]),
            "Data": "DEMO DATA" if p["is_demo_data"] else "Live",
        }
        for p in pharmacies
    ])
    st.dataframe(df, width="stretch", hide_index=True)

    st.markdown("#### Pharmacy Inspection & Approval Controls")
    ph_map = {p["pharmacy_id"]: p for p in pharmacies}
    selected_pid = st.selectbox(
        "Select Pharmacy to Manage",
        options=list(ph_map.keys()),
        format_func=lambda pid: f"{ph_map[pid]['name']} [{ph_map[pid]['status']}] — Owner: {ph_map[pid]['owner_name']}",
    )
    sel = ph_map[selected_pid]

    c1, c2 = st.columns([2, 1.4])
    with c1:
        st.write(f"**Pharmacy:** {sel['name']} (`{sel['status']}`)")
        st.write(f"**Owner:** {sel['owner_name']} (`{sel['owner_mobile']}` · Owner Active: {'Yes' if sel['owner_active'] else 'No'})")
        st.write(f"**Address:** {sel['address']}, {sel['city']}")
        st.write(f"**Contact:** {sel['contact_number']} · **Last Inventory Update:** {format_timestamp_short(sel['last_inv_update'])}")

    with c2:
        st.markdown("**Pharmacy Actions**")
        if sel["status"] in ("Pending", "Rejected"):
            if st.button("✅ Approve Pharmacy", type="primary", width="stretch"):
                ok, msg = update_pharmacy_status(admin_user, sel["pharmacy_id"], "Approved")
                if ok:
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)

        if sel["status"] == "Pending":
            confirm_rej = st.checkbox("Confirm reject application", key=f"rej_chk_{sel['pharmacy_id']}")
            if st.button("❌ Reject Application", disabled=not confirm_rej, width="stretch"):
                ok, msg = update_pharmacy_status(admin_user, sel["pharmacy_id"], "Rejected")
                if ok:
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)

        if sel["status"] == "Approved":
            confirm_susp = st.checkbox("Confirm suspend pharmacy (hides from customer search)", key=f"susp_chk_{sel['pharmacy_id']}")
            if st.button("⛔ Suspend Pharmacy", disabled=not confirm_susp, width="stretch"):
                ok, msg = update_pharmacy_status(admin_user, sel["pharmacy_id"], "Suspended")
                if ok:
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)

        if sel["status"] == "Suspended":
            if st.button("🔄 Reactivate Pharmacy (Approve)", type="primary", width="stretch"):
                ok, msg = update_pharmacy_status(admin_user, sel["pharmacy_id"], "Approved")
                if ok:
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)

        if sel["owner_active"]:
            confirm_own_susp = st.checkbox("Confirm suspend owner account", key=f"own_susp_chk_{sel['owner_id']}")
            if st.button("Suspend Owner Account", disabled=not confirm_own_susp, width="stretch"):
                ok, msg = set_owner_account_status(admin_user, sel["owner_id"], False)
                if ok:
                    st.success(msg)
                    st.rerun()
        else:
            if st.button("Reactivate Owner Account", width="stretch"):
                ok, msg = set_owner_account_status(admin_user, sel["owner_id"], True)
                if ok:
                    st.success(msg)
                    st.rerun()

    st.markdown("##### Recorded Medicines & Stock at Selected Pharmacy (Read-Only)")
    inv_rows = fetch_all(
        """
        SELECT
            m.name AS Medicine,
            m.strength AS Strength,
            m.dosage_form AS Form,
            i.batch_number AS Batch,
            i.quantity AS Qty,
            i.min_stock_level AS "Min Stock",
            i.price AS Price,
            i.expiry_date AS Expiry,
            i.updated_at AS "Updated"
        FROM Inventory i
        INNER JOIN Medicines m ON m.medicine_id = i.medicine_id
        WHERE i.pharmacy_id = ?
        ORDER BY m.name, m.strength
        """,
        (sel["pharmacy_id"],),
    )
    if not inv_rows:
        st.info("No medicines recorded for this pharmacy yet.")
    else:
        inv_df = pd.DataFrame(inv_rows)
        inv_df["Price"] = inv_df["Price"].apply(format_inr)
        inv_df["Updated"] = inv_df["Updated"].apply(format_timestamp_short)
        st.dataframe(inv_df, width="stretch", hide_index=True)
