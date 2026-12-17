"""Admin Central Reservation Monitoring module."""

from typing import Any

import pandas as pd
import streamlit as st

from customer.reservations import RESERVATION_STATUSES
from database.db import fetch_all
from utils.helpers import format_inr, format_timestamp_short
from utils.ui_components import render_section_header


def render_admin_reservations(admin_user: dict[str, Any]) -> None:
    """Monitor all customer-pharmacy reservations across the platform."""
    render_section_header(
        "📦 Central Reservation Monitoring",
        "Platform-wide reservation tracker. Pharmacy owners remain responsible for accepting or rejecting orders.",
    )

    c1, c2 = st.columns([1, 2])
    with c1:
        status_filter = st.selectbox("Filter Status", options=["All", *RESERVATION_STATUSES])
    with c2:
        search_q = st.text_input("Filter by Customer, Pharmacy, or Medicine", placeholder="Type customer, pharmacy, or medicine...")

    rows = fetch_all(
        """
        SELECT
            r.reservation_id,
            u.full_name AS customer_name,
            p.name AS pharmacy_name,
            m.name AS medicine_name,
            m.strength,
            m.dosage_form,
            ri.quantity AS requested_quantity,
            r.total_amount,
            r.prepayment_status,
            r.status,
            r.created_at,
            r.is_demo_data
        FROM Reservations r
        INNER JOIN Users u ON u.user_id = r.customer_id
        INNER JOIN Pharmacies p ON p.pharmacy_id = r.pharmacy_id
        INNER JOIN Reservation_Items ri ON ri.reservation_id = r.reservation_id
        INNER JOIN Medicines m ON m.medicine_id = ri.medicine_id
        ORDER BY r.created_at DESC, r.reservation_id DESC
        """
    )

    if status_filter != "All":
        rows = [r for r in rows if r["status"] == status_filter]
    if search_q.strip():
        q = search_q.strip().lower()
        rows = [
            r for r in rows
            if q in r["customer_name"].lower() or q in r["pharmacy_name"].lower() or q in r["medicine_name"].lower()
        ]

    if not rows:
        st.info("No reservations match the current filters.")
        return

    df = pd.DataFrame([
        {
            "Reservation ID": f"#{r['reservation_id']}",
            "Customer Name": r["customer_name"],
            "Pharmacy Name": r["pharmacy_name"],
            "Medicine Name": f"{r['medicine_name']} ({r['strength']} · {r['dosage_form']})",
            "Requested Qty": r["requested_quantity"],
            "Total Amount": format_inr(r["total_amount"]),
            "Prepayment": r["prepayment_status"],
            "Reservation Status": r["status"],
            "Reservation Date": format_timestamp_short(r["created_at"]),
            "Tag": "DEMO DATA" if r["is_demo_data"] else "Live",
        }
        for r in rows
    ])
    st.dataframe(df, width="stretch", hide_index=True)
