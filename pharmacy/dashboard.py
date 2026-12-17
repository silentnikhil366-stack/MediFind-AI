"""Pharmacy Owner Home Dashboard (SaaS Console Overview + Live Analytics & Stock Charts)."""

from datetime import date, timedelta
from html import escape
from typing import Any

import pandas as pd
import plotly.express as px
import streamlit as st

from database.db import fetch_one
from pharmacy.inventory import get_pharmacy_inventory
from pharmacy.profile import get_owner_pharmacies, render_pharmacy_selector
from pharmacy.sales import get_pharmacy_sales
from utils.helpers import format_inr
from utils.ui_components import render_callout, render_html, render_kpi_cards, render_pastel_kpis, render_section_header, render_soft_hero
from utils.validators import is_expired


def get_pharmacy_dashboard_metrics(pharmacy_id: int) -> dict[str, Any]:
    """Compute all 7 live Dashboard summary cards for an owner's pharmacy."""
    today = date.today()
    today_str = today.strftime("%Y-%m-%d")
    month_prefix = today.strftime("%Y-%m")
    soon_str = (today + timedelta(days=30)).strftime("%Y-%m-%d")

    row = fetch_one(
        """
        SELECT
            (SELECT COUNT(*) FROM Inventory WHERE pharmacy_id = ?) AS total_medicines,
            (SELECT COALESCE(SUM(quantity), 0) FROM Inventory WHERE pharmacy_id = ?) AS total_stock_available,
            (SELECT COALESCE(SUM(total_amount), 0) FROM Sales WHERE pharmacy_id = ? AND sale_date = ?) AS todays_sales,
            (SELECT COALESCE(SUM(total_amount), 0) FROM Sales WHERE pharmacy_id = ? AND sale_date LIKE ?) AS monthly_revenue,
            (SELECT COUNT(*) FROM Reservations WHERE pharmacy_id = ? AND status = 'Pending') AS pending_reservations,
            (SELECT COUNT(*) FROM Inventory WHERE pharmacy_id = ? AND quantity <= min_stock_level) AS low_stock_medicines,
            (SELECT COUNT(*) FROM Inventory WHERE pharmacy_id = ? AND expiry_date <= ?) AS expiring_medicines
        """,
        (
            pharmacy_id,
            pharmacy_id,
            pharmacy_id,
            today_str,
            pharmacy_id,
            f"{month_prefix}%",
            pharmacy_id,
            pharmacy_id,
            pharmacy_id,
            soon_str,
        ),
    )
    return row or {}


def render_pharmacy_dashboard(user: dict[str, Any]) -> None:
    """Render Pharmacy Owner main dashboard overview with 7 KPIs, interactive charts, and quick workflows."""
    pharmacies = get_owner_pharmacies(user["user_id"])
    owner_profile = fetch_one("SELECT * FROM Pharmacy_Owner WHERE user_id = ?", (user["user_id"],))

    render_soft_hero(
        headline_prefix=f"Pharmacy Operations — {user['full_name'].replace(' [DEMO]', '')},",
        headline_accent="Smart Stock & ML Forecasts",
        subtitle="Manage medicines, inventory & suppliers, POS billing, customer reservations, and AI demand forecasts.",
        tone="pharmacy",
        accent_color="green",
        show_doctor=True,
    )

    if not pharmacies:
        render_callout(
            "You have not registered a pharmacy yet. Open 'Pharmacy Profile' to submit your pharmacy for Admin approval.",
            kind="warning",
            title="Setup Required",
        )
        if st.button("Register Pharmacy Now", type="primary", width="stretch"):
            st.session_state["owner_nav"] = "Pharmacy Profile"
            st.rerun()
        return

    pharmacy = render_pharmacy_selector(user["user_id"])
    if pharmacy is None:
        return

    lic_str = f"License: {owner_profile['license_number']}" if owner_profile and owner_profile.get("license_number") else ""
    render_html(
        f'<div class="mf-card" style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:0.75rem;margin-bottom:0.7rem;">'
        f'<div><b>🏥 Store:</b> {escape(pharmacy["name"])} &nbsp;&middot;&nbsp; <b>Address:</b> {escape(pharmacy["address"])}</div>'
        f'<div style="color:#0D9488;font-weight:700;">👤 Owner: {escape(user["full_name"])} &middot; {escape(user["mobile"])} {escape(lic_str)}</div>'
        f'</div>'
    )

    if pharmacy["status"] == "Pending":
        render_callout(
            "Your pharmacy status is Pending Admin Approval. Customers cannot see your inventory until approved.",
            kind="warning",
            title="Pending Verification",
        )
    elif pharmacy["status"] == "Suspended":
        render_callout(
            "This pharmacy is currently Suspended by an administrator and hidden from customer searches.",
            kind="danger",
            title="Account Suspended",
        )
    elif pharmacy["status"] == "Rejected":
        render_callout(
            "This pharmacy application was Rejected by an administrator.",
            kind="danger",
            title="Application Rejected",
        )
    else:
        render_callout(
            f"{pharmacy['name']} is Approved & Live on the Medical Connect with AI (MediFind AI) marketplace.",
            kind="success",
            title="Store Active",
        )

    m = get_pharmacy_dashboard_metrics(pharmacy["pharmacy_id"])
    render_pastel_kpis(
        [
            {"label": "Total Medicines", "value": int(m.get("total_medicines", 0)), "icon": "💊", "tone": "blue"},
            {"label": "Total Stock Available", "value": f"{int(m.get('total_stock_available', 0)):,}", "icon": "📦", "tone": "green"},
            {"label": "Today's Sales", "value": format_inr(m.get("todays_sales", 0)), "icon": "🧾", "tone": "blue"},
            {"label": "Monthly Revenue", "value": format_inr(m.get("monthly_revenue", 0)), "icon": "💰", "tone": "green"},
        ]
    )
    render_kpi_cards(
        [
            {"label": "Pending Reservations", "value": int(m.get("pending_reservations", 0)), "tone": "blue"},
            {"label": "Low Stock Medicines", "value": int(m.get("low_stock_medicines", 0)), "tone": "amber"},
            {"label": "Expiring / Expired (<=30d)", "value": int(m.get("expiring_medicines", 0)), "tone": "red"},
        ],
        columns_per_row=3,
    )

    # Interactive Sales Performance & Stock Analysis Charts
    sales_rows = get_pharmacy_sales(pharmacy["pharmacy_id"])
    inv_rows = get_pharmacy_inventory(pharmacy["pharmacy_id"])

    ch1, ch2 = st.columns(2)
    with ch1:
        if sales_rows:
            sdf = pd.DataFrame(sales_rows)
            daily = sdf.groupby("sale_date", as_index=False)["total_amount"].sum().sort_values("sale_date").tail(14)
            fig_s = px.area(daily, x="sale_date", y="total_amount", title="Sales Performance Trend (Last 14 Active Days)", markers=True)
            fig_s.update_traces(line_color="#0E5CD6", fillcolor="rgba(14, 92, 214, 0.14)")
            fig_s.update_layout(template="plotly_white", font=dict(color="#0F172A"), xaxis_title="Date", yaxis_title="Revenue (₹)")
            st.plotly_chart(fig_s, width="stretch")
        else:
            st.info("Record sales to view daily revenue performance chart.")

    with ch2:
        if inv_rows:
            today = date.today()
            soon_dt = today + timedelta(days=30)
            status_counts = {"Healthy": 0, "Low Stock": 0, "Out of Stock": 0, "Expiring/Expired": 0}
            for r in inv_rows:
                exp_s = str(r["expiry_date"])[:10]
                if is_expired(exp_s) or exp_s <= soon_dt.strftime("%Y-%m-%d"):
                    status_counts["Expiring/Expired"] += 1
                elif int(r["quantity"]) == 0:
                    status_counts["Out of Stock"] += 1
                elif int(r["quantity"]) <= int(r["min_stock_level"]):
                    status_counts["Low Stock"] += 1
                else:
                    status_counts["Healthy"] += 1
            st_df = pd.DataFrame([{"Status": k, "Batches": v} for k, v in status_counts.items() if v > 0])
            fig_i = px.pie(
                st_df,
                names="Status",
                values="Batches",
                hole=0.48,
                title="Stock Health Breakdown",
                color_discrete_sequence=["#0E9F6E", "#0E5CD6", "#F59E0B", "#DC2626"],
            )
            fig_i.update_layout(template="plotly_white", font=dict(color="#0F172A"))
            st.plotly_chart(fig_i, width="stretch")
        else:
            st.info("Add medicines to view stock health breakdown.")

    render_section_header("Store Management Quick Actions", "Jump directly to pharmacy workflows.")
    q1, q2, q3, q4 = st.columns(4)
    actions = [
        (q1, "💊 Medicine Management", "Add medicines with images, update prices or delete.", "Open Medicine Manager", "Medicine Management"),
        (q2, "🧾 Record Sales & Bills", "Multi-item POS billing, discounts & printable receipts.", "Open Sales & Billing", "Record Sales"),
        (q3, "📈 AI Stock Prediction", "Demand forecast, restock qty & seasonal demand.", "Open AI Forecast", "AI Stock Prediction"),
        (q4, "📥 Reservations", "Accept, hold stock, mark Ready or Collected.", "Manage Reservations", "Reservations"),
    ]
    for col, title, desc, btn_txt, nav_target in actions:
        with col:
            render_html(f'<div class="mf-card"><h4>{title}</h4><p style="font-size:0.9rem;margin:0;">{desc}</p></div>')
            if st.button(btn_txt, key=f"own_quick_{nav_target}", width="stretch"):
                st.session_state["owner_nav"] = nav_target
                st.rerun()
