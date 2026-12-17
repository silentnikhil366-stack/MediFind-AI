"""Admin Overview, Complaints & Support, and Platform Settings."""

from pathlib import Path
from typing import Any, Optional, Tuple

import pandas as pd
import plotly.express as px
import streamlit as st

from authentication.auth import change_user_password
from database.db import fetch_all, fetch_one, transaction
from utils.helpers import format_inr, format_timestamp_short, log_activity
from utils.ui_components import render_html, render_kpi_cards, render_section_header, render_soft_hero


def get_admin_overview_metrics(db_path: Optional[str | Path] = None) -> dict[str, Any]:
    """Fetch all 10 live database platform metrics for Admin Overview."""
    row = fetch_one(
        """
        SELECT
            (SELECT COUNT(*) FROM Users WHERE role = 'customer') AS total_customers,
            (SELECT COUNT(*) FROM Pharmacies) AS total_pharmacies,
            (SELECT COUNT(*) FROM Users WHERE role = 'pharmacy_owner') AS total_owners,
            (SELECT COUNT(*) FROM Medicines) AS total_medicines,
            (SELECT COUNT(*) FROM Reservations) AS total_reservations,
            (SELECT COUNT(*) FROM Reservations WHERE status = 'Pending') AS pending_reservations,
            (SELECT COUNT(*) FROM Reservations WHERE status = 'Completed') AS completed_reservations,
            (SELECT COUNT(*) FROM Pharmacies p INNER JOIN Users u ON u.user_id = p.owner_id WHERE p.status = 'Approved' AND u.is_active = 1) AS active_pharmacies,
            (SELECT COALESCE(SUM(total_amount), 0) FROM Sales) AS total_sales_amount,
            (SELECT COUNT(*) FROM Activity_Logs WHERE date(created_at) = date('now', 'localtime')) AS activities_today
        """,
        db_path=db_path,
    )
    return row or {}


def resolve_complaint(
    admin_user: dict[str, Any],
    complaint_id: int,
    new_status: str,
    admin_notes: str,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, str]:
    """Update complaint status and resolution notes with audit logging."""
    if admin_user.get("role") != "admin":
        return False, "Unauthorized."
    if new_status not in ("Open", "In Review", "Resolved", "Dismissed"):
        return False, "Invalid complaint status."

    comp = fetch_one("SELECT * FROM Complaints WHERE complaint_id = ?", (complaint_id,), db_path=db_path)
    if comp is None:
        return False, "Complaint not found."

    with transaction(db_path) as conn:
        conn.execute(
            """
            UPDATE Complaints
            SET status = ?, admin_notes = ?, updated_at = datetime('now', 'localtime')
            WHERE complaint_id = ?
            """,
            (new_status, (admin_notes or "").strip(), complaint_id),
        )

    log_activity(
        actor_id=admin_user["user_id"],
        actor_role="admin",
        actor_name=admin_user["full_name"],
        pharmacy_id=comp.get("pharmacy_id"),
        activity_type="Complaint Reviewed",
        description=f"Updated complaint #{complaint_id} status to '{new_status}'.",
        db_path=db_path,
    )
    return True, f"Complaint #{complaint_id} updated to '{new_status}'."


def render_admin_overview(admin_user: dict[str, Any]) -> None:
    """Render Admin Overview with 10 real database KPI cards, charts, and recent activity."""
    render_soft_hero(
        headline_prefix="MediFind AI Platform Control,",
        headline_accent="Governance & Live Analytics",
        subtitle=f"Signed in as {admin_user['full_name']}. Monitor marketplace operations, approve pharmacies, and audit platform activity.",
        tone="admin",
        accent_color="blue",
        show_doctor=True,
    )

    m = get_admin_overview_metrics()
    render_kpi_cards(
        [
            {"label": "Registered Customers", "value": m.get("total_customers", 0), "tone": "blue"},
            {"label": "Registered Pharmacies", "value": m.get("total_pharmacies", 0), "tone": "teal"},
            {"label": "Pharmacy Owners", "value": m.get("total_owners", 0), "tone": "blue"},
            {"label": "Registered Medicines", "value": m.get("total_medicines", 0), "tone": "green"},
            {"label": "Active Pharmacies", "value": m.get("active_pharmacies", 0), "tone": "teal"},
            {"label": "Total Reservations", "value": m.get("total_reservations", 0), "tone": "blue"},
            {"label": "Pending Reservations", "value": m.get("pending_reservations", 0), "tone": "amber"},
            {"label": "Completed Reservations", "value": m.get("completed_reservations", 0), "tone": "green"},
            {"label": "Total Recorded Sales", "value": format_inr(m.get("total_sales_amount", 0)), "tone": "blue"},
            {"label": "Activities Today", "value": m.get("activities_today", 0), "tone": "teal"},
        ],
        columns_per_row=5,
    )

    c_ch1, c_ch2 = st.columns(2)
    with c_ch1:
        ph_status = fetch_all("SELECT status, COUNT(*) AS count FROM Pharmacies GROUP BY status")
        if ph_status:
            fig = px.pie(
                pd.DataFrame(ph_status),
                names="status",
                values="count",
                title="Pharmacy Approval Breakdown",
                hole=0.45,
                color_discrete_sequence=["#0B5ED7", "#0D9488", "#F59E0B", "#DC2626"],
            )
            fig.update_layout(template="plotly_white", font=dict(color="#0F172A"))
            st.plotly_chart(fig, width="stretch")
    with c_ch2:
        res_status = fetch_all("SELECT status, COUNT(*) AS count FROM Reservations GROUP BY status")
        if res_status:
            fig2 = px.bar(pd.DataFrame(res_status), x="status", y="count", title="Reservation Status Overview")
            fig2.update_traces(marker_color="#0B5ED7")
            fig2.update_layout(template="plotly_white", font=dict(color="#0F172A"))
            st.plotly_chart(fig2, width="stretch")

    render_section_header("Recent Platform Activity", "Live audited actions across customers, pharmacy owners, and administrators.")
    recent_logs = fetch_all(
        "SELECT actor_name AS Actor, actor_role AS Role, activity_type AS Activity, description AS Details, created_at AS Time FROM Activity_Logs ORDER BY log_id DESC LIMIT 12"
    )
    if recent_logs:
        ldf = pd.DataFrame(recent_logs)
        ldf["Time"] = ldf["Time"].apply(format_timestamp_short)
        st.dataframe(ldf, width="stretch", hide_index=True)


def render_complaints_support(admin_user: dict[str, Any]) -> None:
    """Render Admin Complaints and Support review workflow."""
    render_section_header("🛟 Complaints & Support", "Review user-submitted tickets and log resolution notes.")
    complaints = fetch_all(
        """
        SELECT
            c.*,
            u.full_name AS reporter_name,
            u.mobile AS reporter_mobile,
            COALESCE(p.name, 'Platform-Wide') AS pharmacy_name
        FROM Complaints c
        INNER JOIN Users u ON u.user_id = c.user_id
        LEFT JOIN Pharmacies p ON p.pharmacy_id = c.pharmacy_id
        ORDER BY CASE c.status WHEN 'Open' THEN 0 WHEN 'In Review' THEN 1 ELSE 2 END, c.created_at DESC
        """
    )
    if not complaints:
        st.info("No customer or owner complaints recorded.")
        return

    df = pd.DataFrame([
        {
            "ID": f"#{c['complaint_id']}",
            "Reporter": c["reporter_name"],
            "Pharmacy": c["pharmacy_name"],
            "Subject": c["subject"],
            "Status": c["status"],
            "Submitted": format_timestamp_short(c["created_at"]),
            "Tag": "DEMO DATA" if c["is_demo_data"] else "Live",
        }
        for c in complaints
    ])
    st.dataframe(df, width="stretch", hide_index=True)

    comp_map = {c["complaint_id"]: c for c in complaints}
    sel_cid = st.selectbox(
        "Select Ticket to Review",
        options=list(comp_map.keys()),
        format_func=lambda cid: f"#{cid} · {comp_map[cid]['subject']} [{comp_map[cid]['status']}]",
    )
    sel = comp_map[sel_cid]
    st.write(f"**Reporter:** {sel['reporter_name']} (`{sel['reporter_mobile']}`)")
    st.write(f"**Related Pharmacy:** {sel['pharmacy_name']}")
    st.write(f"**Description:** {sel['description']}")

    with st.form("admin_complaint_form"):
        statuses = ["Open", "In Review", "Resolved", "Dismissed"]
        new_status = st.selectbox("Status", options=statuses, index=statuses.index(sel["status"]))
        notes = st.text_area("Admin Resolution Notes", value=sel.get("admin_notes", ""))
        if st.form_submit_button("Update Complaint Status", type="primary", width="stretch"):
            ok, msg = resolve_complaint(admin_user, sel["complaint_id"], new_status, notes)
            if ok:
                st.success(msg)
                st.rerun()
            else:
                st.error(msg)


def render_admin_settings(admin_user: dict[str, Any]) -> None:
    """Render Admin security & platform settings."""
    render_section_header("⚙️ Admin Settings & Platform Governance", "Security controls and administrator credential management.")
    c1, c2 = st.columns(2)
    with c1:
        render_html(
            '<div class="mf-card">'
            '<h4>Security &amp; Compliance Policy</h4>'
            '<ul>'
            '<li>Customer and pharmacy owner self-registration for Admin is blocked at UI, auth, and SQLite schema levels.</li>'
            '<li>Passwords use salted <b>bcrypt</b> hashing and are never exposed in plaintext.</li>'
            '<li>Admin registration requires dual Email + Phone (+91) OTP verification and Super-Admin invitation or approval.</li>'
            '<li>Admin login &amp; password reset enforce HMAC-hashed 5-minute OTPs with revocable JWT sessions.</li>'
            '<li>Only Approved pharmacies with active owners appear in customer searches.</li>'
            '</ul></div>'
        )
    with c2:
        with st.form("admin_pw_form"):
            st.markdown("#### Change Administrator Password")
            cur_pw = st.text_input("Current Password", type="password")
            new_pw = st.text_input("New Password", type="password")
            conf_pw = st.text_input("Confirm New Password", type="password")
            if st.form_submit_button("Update Admin Password", type="primary", width="stretch"):
                from utils.validators import validate_admin_password

                ok_strong, msg_strong = validate_admin_password(new_pw, conf_pw)
                if not ok_strong:
                    st.error(msg_strong)
                else:
                    ok, msg = change_user_password(
                        admin_user["user_id"], cur_pw, new_pw, conf_pw, is_admin=True
                    )
                    if ok:
                        st.success(msg)
                    else:
                        st.error(msg)

    # Super-Admin Invitations & Pending Admin Registration Governance
    if admin_user.get("admin_role") == "super_admin":
        from authentication.admin_auth import (
            create_super_admin_invitation,
            get_pending_admin_registrations,
            update_admin_approval_status,
        )

        render_section_header(
            "🛡️ Super-Admin Invitations & Admin Approvals",
            "Only authorized Super-Admins can issue registration invitations or approve pending Admin registrations.",
        )
        inv_col, app_col = st.columns([1.05, 1.35])
        with inv_col:
            with st.container(border=True):
                st.markdown("#### Issue Admin Invitation Code")
                inv_email = st.text_input("Invitee Email ID", placeholder="new.admin@domain.com", key="sa_invite_email")
                inv_role = st.selectbox("Assigned Admin Role", options=["admin", "super_admin"], key="sa_invite_role")
                if st.button("🎟️ Generate One-Time Invitation Code", type="primary", width="stretch", key="sa_gen_invite_btn"):
                    ok_i, _, inv_data = create_super_admin_invitation(admin_user, inv_email, target_role=inv_role)
                    if ok_i:
                        st.success(inv_data["message"])
                        st.code(inv_data["invitation_code"], language=None)
                    else:
                        st.error(inv_data["message"])

        with app_col:
            with st.container(border=True):
                st.markdown("#### Registered Administrators & Approval Queue")
                all_admins = get_pending_admin_registrations()
                if all_admins:
                    adm_df = pd.DataFrame([
                        {
                            "ID": a.get("admin_code") or f"ADM-{a['admin_id']:03d}",
                            "Full Name": a["full_name"],
                            "Email": a.get("email", ""),
                            "Phone": f"+91{a['mobile']}",
                            "Role": a.get("role", "admin"),
                            "Verified": f"E:{'✓' if a.get('email_verified') else '✗'} P:{'✓' if a.get('phone_verified') else '✗'}",
                            "Status": a.get("approval_status", "Approved"),
                        }
                        for a in all_admins
                    ])
                    st.dataframe(adm_df, width="stretch", hide_index=True)

                pending_list = [a for a in all_admins if a.get("approval_status") == "Pending Approval"]
                if pending_list:
                    sel_aid = st.selectbox(
                        "Review Pending Admin Registration",
                        options=[a["admin_id"] for a in pending_list],
                        format_func=lambda aid: next(
                            f"{x.get('admin_code') or aid} · {x['full_name']} ({x['email']})"
                            for x in pending_list
                            if x["admin_id"] == aid
                        ),
                        key="sa_pending_sel",
                    )
                    ap1, ap2 = st.columns(2)
                    with ap1:
                        if st.button("✅ Approve Admin", type="primary", width="stretch", key="sa_approve_btn"):
                            ok_a, _, adata = update_admin_approval_status(admin_user, sel_aid, "Approved")
                            if ok_a:
                                st.success(adata["message"])
                                st.rerun()
                            else:
                                st.error(adata["message"])
                    with ap2:
                        if st.button("❌ Reject Admin", type="secondary", width="stretch", key="sa_reject_btn"):
                            ok_r, _, rdata = update_admin_approval_status(admin_user, sel_aid, "Rejected")
                            if ok_r:
                                st.warning(rdata["message"])
                                st.rerun()
                            else:
                                st.error(rdata["message"])
                else:
                    st.caption("No pending Admin registration approvals in queue.")
