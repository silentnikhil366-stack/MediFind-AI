"""Admin Platform Activity Logs viewer and filters."""

from typing import Any

import pandas as pd
import streamlit as st

from database.db import fetch_all
from utils.helpers import format_timestamp_short
from utils.ui_components import render_callout, render_section_header


def render_activity_logs(admin_user: dict[str, Any]) -> None:
    """Display audited platform activities with filters by date, user, pharmacy, and type."""
    render_section_header("📜 Platform Activity Logs", "Audit registrations, approvals, stock changes, sales, and reservations.")
    render_callout(
        "Security policy: passwords and OTP tokens are strictly excluded and never stored in activity logs.",
        kind="info",
        title="Privacy Guard",
    )

    logs = fetch_all(
        """
        SELECT
            a.log_id,
            a.actor_name,
            a.actor_role,
            COALESCE(p.name, 'Platform-Wide') AS pharmacy_name,
            a.activity_type,
            a.description,
            a.created_at
        FROM Activity_Logs a
        LEFT JOIN Pharmacies p ON p.pharmacy_id = a.pharmacy_id
        ORDER BY a.created_at DESC, a.log_id DESC
        """
    )
    if not logs:
        st.info("No activity logs recorded yet.")
        return

    users_list = ["All"] + sorted({r["actor_name"] for r in logs})
    pharm_list = ["All"] + sorted({r["pharmacy_name"] for r in logs})
    types_list = ["All"] + sorted({r["activity_type"] for r in logs})

    f1, f2, f3, f4 = st.columns(4)
    with f1:
        use_date_filter = st.checkbox("Filter by Date")
        target_date = st.date_input("Date") if use_date_filter else None
    with f2:
        sel_user = st.selectbox("Filter by User / Owner", options=users_list)
    with f3:
        sel_pharm = st.selectbox("Filter by Pharmacy", options=pharm_list)
    with f4:
        sel_type = st.selectbox("Filter by Activity Type", options=types_list)

    filtered = logs
    if use_date_filter and target_date is not None:
        d_str = target_date.strftime("%Y-%m-%d")
        filtered = [r for r in filtered if r["created_at"].startswith(d_str)]
    if sel_user != "All":
        filtered = [r for r in filtered if r["actor_name"] == sel_user]
    if sel_pharm != "All":
        filtered = [r for r in filtered if r["pharmacy_name"] == sel_pharm]
    if sel_type != "All":
        filtered = [r for r in filtered if r["activity_type"] == sel_type]

    st.caption(f"Showing {len(filtered)} activity record(s).")
    if filtered:
        df = pd.DataFrame([
            {
                "Log ID": r["log_id"],
                "User / Actor": f"{r['actor_name']} ({r['actor_role']})",
                "Pharmacy": r["pharmacy_name"],
                "Activity Type": r["activity_type"],
                "Description": r["description"],
                "Date & Time": format_timestamp_short(r["created_at"]),
            }
            for r in filtered
        ])
        st.dataframe(df, width="stretch", hide_index=True)
