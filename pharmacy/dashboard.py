"""Pharmacy Owner Home Dashboard (Executive Reports Summary, Connected Report Links & Live Analytics)."""

from datetime import date, timedelta
from html import escape
from typing import Any

import pandas as pd
import plotly.express as px
import streamlit as st

from aiml.stock_prediction import predict_pharmacy_stockouts
from database.db import fetch_one
from pharmacy.inventory import (
    analyze_inventory_with_ml,
    get_pharmacy_inventory,
    get_pharmacy_stock_history,
    get_saved_pharmacy_medicines,
    sort_enriched_inventory,
)
from pharmacy.profile import get_owner_pharmacies, render_pharmacy_selector
from pharmacy.reservations import get_owner_reservations
from pharmacy.sales import get_pharmacy_sales
from utils.helpers import (
    dataframe_to_csv_bytes,
    format_inr,
    format_timestamp_short,
    multi_sheet_excel_bytes,
)
from utils.ui_components import (
    render_callout,
    render_html,
    render_kpi_cards,
    render_pastel_kpis,
    render_section_header,
    render_soft_hero,
)


def get_pharmacy_dashboard_metrics(pharmacy_id: int) -> dict[str, Any]:
    """Compute live Dashboard summary KPIs for an owner's pharmacy."""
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


def _nav_to(page_name: str) -> None:
    st.session_state["owner_nav"] = page_name
    st.rerun()


def render_pharmacy_dashboard(user: dict[str, Any]) -> None:
    """Render Pharmacy Owner main dashboard with live summary of all reports and connected links."""
    pharmacies = get_owner_pharmacies(user["user_id"])
    owner_profile = fetch_one("SELECT * FROM Pharmacy_Owner WHERE user_id = ?", (user["user_id"],))

    render_soft_hero(
        headline_prefix=f"Pharmacy Operations — {user['full_name'].replace(' [DEMO]', '')},",
        headline_accent="All Reports & Executive Summary",
        subtitle="View live summaries across Medicine Management, AI/ML Stock Control, Reservations, Stock Predictions, and Sales Analytics.",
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
            _nav_to("Pharmacy Profile")
        return

    pharmacy = render_pharmacy_selector(user["user_id"])
    if pharmacy is None:
        return

    pid = int(pharmacy["pharmacy_id"])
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

    # Pull live datasets from every pharmacy report
    inv_rows = get_pharmacy_inventory(pid)
    saved_rows = get_saved_pharmacy_medicines(pid)
    stock_source = saved_rows if saved_rows else inv_rows
    enriched_inv = sort_enriched_inventory(analyze_inventory_with_ml(pid, stock_source), "Increasing")
    out_items = [r for r in enriched_inv if r["is_out_of_stock"]]
    low_items = [r for r in enriched_inv if r["is_low_stock"]]
    healthy_items = [r for r in enriched_inv if not r["needs_alert"]]

    sales_rows = get_pharmacy_sales(pid)
    res_rows = get_owner_reservations(pid)
    hist_rows = get_pharmacy_stock_history(pid)
    preds = predict_pharmacy_stockouts(pid, horizon_days=14)

    today = date.today()
    today_str = today.strftime("%Y-%m-%d")
    week_ago = (today - timedelta(days=6)).strftime("%Y-%m-%d")
    month_prefix = today.strftime("%Y-%m")

    total_stock_units = sum(int(r["quantity"]) for r in inv_rows)
    inv_valuation = round(sum(int(r["quantity"]) * float(r["price"]) for r in inv_rows), 2)
    today_sales_amt = round(sum(float(s["total_amount"]) for s in sales_rows if str(s["sale_date"]) == today_str), 2)
    weekly_sales_amt = round(sum(float(s["total_amount"]) for s in sales_rows if str(s["sale_date"]) >= week_ago), 2)
    monthly_rev_amt = round(sum(float(s["total_amount"]) for s in sales_rows if str(s["sale_date"]).startswith(month_prefix)), 2)

    pending_res = sum(1 for r in res_rows if r["status"] == "Pending")
    active_res = sum(1 for r in res_rows if r["status"] in ("Pending", "Accepted", "Ready for Pickup"))
    completed_res = sum(1 for r in res_rows if r["status"] == "Completed")
    cancelled_res = sum(1 for r in res_rows if r["status"] == "Cancelled")
    total_deposits = round(
        sum(
            float(r.get("deposit_paid") or (float(r["total_amount"]) * 0.5 if r["prepayment_status"] == "Demo Prepaid" else 0.0))
            for r in res_rows
        ),
        2,
    )

    crit_high_preds = [p for p in preds if p["risk_level"] in ("Critical", "High")]
    total_reorder_units = sum(int(p["recommended_purchase_qty"]) for p in crit_high_preds)

    # Top Executive Summary KPIs
    render_pastel_kpis(
        [
            {"label": "Total Medicines", "value": len(inv_rows), "icon": "💊", "tone": "blue"},
            {"label": "Total Stock Available", "value": f"{total_stock_units:,}", "icon": "📦", "tone": "green"},
            {"label": "Inventory Valuation", "value": format_inr(inv_valuation), "icon": "🏷️", "tone": "blue"},
            {"label": "Monthly Revenue", "value": format_inr(monthly_rev_amt), "icon": "💰", "tone": "green"},
        ]
    )
    render_kpi_cards(
        [
            {"label": "Active Reservations", "value": f"{active_res} ({pending_res} Pending)", "tone": "blue"},
            {"label": "50% Deposits Collected", "value": format_inr(total_deposits), "tone": "teal"},
            {"label": "Low Stock (Rule + AI)", "value": len(low_items), "tone": "amber"},
            {"label": "Out of Stock (= 0)", "value": len(out_items), "tone": "red"},
        ],
        columns_per_row=4,
    )

    if out_items or low_items:
        alert_col, btn_col = st.columns([3.2, 1.0], vertical_alignment="center")
        with alert_col:
            if out_items:
                st.error(f"🚨 {len(out_items)} Out-of-Stock & {len(low_items)} Low-Stock medicine(s) flagged in Stock Control.")
            else:
                st.warning(f"⚠️ {len(low_items)} Low-Stock / AI-Predicted shortage medicine(s) flagged in Stock Control.")
        with btn_col:
            if st.button("View Stock Alerts →", key="dash_goto_inv_alert", type="primary", width="stretch"):
                _nav_to("Inventory Management")

    # Connected Reports Overview Table & Master Exports
    render_section_header(
        "📋 Connected Reports — Live Executive Summary",
        "All pharmacy portal reports aggregated live with one-click navigation links and downloadable exports.",
    )
    report_overview_df = pd.DataFrame([
        {
            "Report": "💊 Medicine Management",
            "Tracked Scope": f"{len(saved_rows)} Saved · {len(inv_rows)} Total Catalog",
            "Key Summary Metric": f"Shelf Value {format_inr(inv_valuation)}",
            "Status / Highlights": f"{len(saved_rows)} custom/saved items ready for edit & billing",
        },
        {
            "Report": "📦 Inventory & AI Stock Control",
            "Tracked Scope": f"{len(enriched_inv)} Tracked Medicines",
            "Key Summary Metric": f"{len(low_items)} Low · {len(out_items)} Out of Stock",
            "Status / Highlights": f"{len(healthy_items)} healthy · Low/Out prioritized on top",
        },
        {
            "Report": "📜 Stock History Ledger",
            "Tracked Scope": f"{len(hist_rows)} Recorded Movements",
            "Key Summary Metric": hist_rows[0]["change_type"] if hist_rows else "No movements yet",
            "Status / Highlights": hist_rows[0]["medicine_name"] if hist_rows else "Synced across edits, sales & reservations",
        },
        {
            "Report": "📥 Customer Reservations & Deposits",
            "Tracked Scope": f"{len(res_rows)} Total ({active_res} Active)",
            "Key Summary Metric": f"50% Deposits: {format_inr(total_deposits)}",
            "Status / Highlights": f"{completed_res} Completed · {cancelled_res} Cancelled (missed pickup non-refundable)",
        },
        {
            "Report": "📈 AI Stock-Out Prediction",
            "Tracked Scope": f"{len(preds)} Forecasted SKUs (14d)",
            "Key Summary Metric": f"{len(crit_high_preds)} Critical / High Risk",
            "Status / Highlights": f"Suggested Restock: +{total_reorder_units} pack(s)",
        },
        {
            "Report": "📉 Sales Analytics & Revenue",
            "Tracked Scope": f"{len(sales_rows)} Total Transactions",
            "Key Summary Metric": f"7d: {format_inr(weekly_sales_amt)} · Today: {format_inr(today_sales_amt)}",
            "Status / Highlights": f"Monthly Revenue: {format_inr(monthly_rev_amt)}",
        },
    ])
    st.dataframe(report_overview_df, width="stretch", hide_index=True, key=f"dash_reports_summary_{pid}")

    # Build clean DataFrames for one-click report downloads right from Dashboard
    inv_export_df = pd.DataFrame([
        {
            "Medicine Name": r["medicine_name"],
            "Strength & Form": f"{r['strength']} · {r['dosage_form']}",
            "Price per Pack (₹)": float(r["price"]),
            "Quantity": int(r["qty"]),
            "Minimum Stock": int(r["min_stock"]),
            "Stock Status": r["stock_status"],
            "AI Risk": r["ai_risk_level"],
            "Est. Days Left": round(float(r["ai_days_left"]), 1),
            "AI Reorder Qty": int(r["ai_reorder_qty"]),
        }
        for r in enriched_inv
    ])
    pred_export_df = pd.DataFrame([
        {
            "Medicine": p["medicine_name"],
            "Current Stock": int(p["current_stock"]),
            "Predicted 14d Demand": float(p["predicted_14d_demand"]),
            "Est. Stock-Out Date": p["estimated_stockout_date"],
            "Risk Level": p["risk_level"],
            "Recommended Reorder Qty": int(p["recommended_purchase_qty"]),
            "Model Basis": p["model_method"],
        }
        for p in preds
    ])
    res_export_df = pd.DataFrame([
        {
            "Reservation ID": r["reservation_id"],
            "Customer": r["customer_name"],
            "Medicine Name": f"{r['medicine_name']} ({r['strength']})",
            "Quantity": int(r["quantity"]),
            "Price (₹)": float(r["total_amount"]),
            "Half Paid (50%)": float(r.get("deposit_paid") or (float(r["total_amount"]) * 0.5 if r["prepayment_status"] == "Demo Prepaid" else 0.0)),
            "Owner Number": r.get("owner_payment_number") or str(user.get("mobile") or ""),
            "Pickup Timing": r.get("pickup_time") or "",
            "Status": r["status"],
        }
        for r in res_rows
    ])
    sales_export_df = pd.DataFrame([
        {
            "Invoice": s.get("invoice_number") or f"INV-{s['sale_id']}",
            "Date": s["sale_date"],
            "Medicine": f"{s['medicine_name']} ({s['strength']})",
            "Qty Sold": int(s["quantity_sold"]),
            "Total Amount (₹)": float(s["total_amount"]),
        }
        for s in sales_rows
    ])
    hist_export_df = pd.DataFrame([
        {
            "Medicine": f"{h['medicine_name']} ({h['strength']})",
            "Action": h["change_type"],
            "Before": h["quantity_before"],
            "Change": f"{h['quantity_change']:+d}",
            "After": h["quantity_after"],
        }
        for h in hist_rows
    ])

    exp_c1, exp_c2 = st.columns(2)
    with exp_c1:
        st.download_button(
            "📥 Export Master Summary Report (CSV)",
            data=dataframe_to_csv_bytes(report_overview_df),
            file_name=f"pharmacy_master_summary_{pid}.csv",
            mime="text/csv",
            width="stretch",
            key=f"dash_master_csv_{pid}",
        )
    with exp_c2:
        st.download_button(
            "📊 Export Complete Multi-Report Workbook (Excel)",
            data=multi_sheet_excel_bytes(
                {
                    "Reports Summary": report_overview_df,
                    "Inventory & AI Stock": inv_export_df,
                    "AI Predictions": pred_export_df,
                    "Reservations": res_export_df,
                    "Sales Analytics": sales_export_df,
                    "Stock History": hist_export_df,
                }
            ),
            file_name=f"pharmacy_all_reports_{pid}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            width="stretch",
            key=f"dash_master_xlsx_{pid}",
        )

    # Direct Report Link Cards + Live Snapshots (6 Connected Modules)
    render_section_header(
        "🔗 Direct Report Links & Mini Previews",
        "Inspect key metrics and jump straight to any full pharmacy report.",
    )
    row1 = st.columns(3)
    with row1[0]:
        with st.container(border=True):
            st.markdown("#### 💊 Medicine Management")
            st.caption(f"Saved: **{len(saved_rows)}** | Total Catalog: **{len(inv_rows)}**")
            preview_meds = (saved_rows or inv_rows)[:3]
            for pm in preview_meds:
                st.write(f"• {pm['medicine_name']} — {format_inr(pm['price'])} (Qty {pm['quantity']})")
            if not preview_meds:
                st.info("No medicines added yet.")
            if st.button("Open Medicine Management →", key="dash_link_med_mgmt", type="primary", width="stretch"):
                _nav_to("Medicine Management")

    with row1[1]:
        with st.container(border=True):
            st.markdown("#### 📦 Inventory & AI Stock Report")
            st.caption(f"Low Stock: **{len(low_items)}** | Out of Stock: **{len(out_items)}**")
            top_alerts = (out_items + low_items)[:3] or enriched_inv[:3]
            for ai_r in top_alerts:
                st.write(f"• {ai_r['medicine_name']} — Qty {ai_r['qty']}/{ai_r['min_stock']} (**{ai_r['stock_status']}**)")
            c_a, c_b = st.columns(2)
            with c_a:
                if st.button("Open Report →", key="dash_link_inv", type="primary", width="stretch"):
                    _nav_to("Inventory Management")
            with c_b:
                st.download_button(
                    "CSV",
                    data=dataframe_to_csv_bytes(inv_export_df),
                    file_name=f"inventory_summary_{pid}.csv",
                    mime="text/csv",
                    width="stretch",
                    key=f"dash_dl_inv_{pid}",
                )

    with row1[2]:
        with st.container(border=True):
            st.markdown("#### 📥 Reservations & Deposits Report")
            st.caption(f"Active: **{active_res}** | Deposits: **{format_inr(total_deposits)}**")
            for rr in res_rows[:3]:
                st.write(f"• #{rr['reservation_id']} {rr['medicine_name']} (Qty {rr['quantity']}) — **{rr['status']}**")
            if not res_rows:
                st.info("No reservations recorded yet.")
            c_a, c_b = st.columns(2)
            with c_a:
                if st.button("Open Report →", key="dash_link_res", type="primary", width="stretch"):
                    _nav_to("Reservations")
            with c_b:
                st.download_button(
                    "CSV",
                    data=dataframe_to_csv_bytes(res_export_df),
                    file_name=f"reservations_summary_{pid}.csv",
                    mime="text/csv",
                    width="stretch",
                    key=f"dash_dl_res_{pid}",
                )

    row2 = st.columns(3)
    with row2[0]:
        with st.container(border=True):
            st.markdown("#### 📈 AI Stock Prediction Report")
            st.caption(f"Critical/High Risk: **{len(crit_high_preds)}** | Reorder: **+{total_reorder_units}**")
            for pr in preds[:3]:
                st.write(f"• {pr['medicine_name'].split('(')[0].strip()} — **{pr['risk_level']}** ({pr['days_until_stockout']}d left)")
            if not preds:
                st.info("Add inventory to generate forecasts.")
            c_a, c_b = st.columns(2)
            with c_a:
                if st.button("Open Report →", key="dash_link_pred", type="primary", width="stretch"):
                    _nav_to("AI Stock Prediction")
            with c_b:
                st.download_button(
                    "CSV",
                    data=dataframe_to_csv_bytes(pred_export_df),
                    file_name=f"ai_predictions_summary_{pid}.csv",
                    mime="text/csv",
                    width="stretch",
                    key=f"dash_dl_pred_{pid}",
                )

    with row2[1]:
        with st.container(border=True):
            st.markdown("#### 📉 Sales Analytics Report")
            st.caption(f"Today: **{format_inr(today_sales_amt)}** | Weekly: **{format_inr(weekly_sales_amt)}**")
            if sales_rows:
                sdf_top = (
                    pd.DataFrame(sales_rows)
                    .groupby("medicine_name", as_index=False)["total_amount"]
                    .sum()
                    .sort_values("total_amount", ascending=False)
                    .head(3)
                )
                for _, sr in sdf_top.iterrows():
                    st.write(f"• {sr['medicine_name']} — {format_inr(sr['total_amount'])}")
            else:
                st.info("No sales recorded yet.")
            c_a, c_b = st.columns(2)
            with c_a:
                if st.button("Open Report →", key="dash_link_sales", type="primary", width="stretch"):
                    _nav_to("Sales Analytics")
            with c_b:
                st.download_button(
                    "CSV",
                    data=dataframe_to_csv_bytes(sales_export_df),
                    file_name=f"sales_summary_{pid}.csv",
                    mime="text/csv",
                    width="stretch",
                    key=f"dash_dl_sales_{pid}",
                )

    with row2[2]:
        with st.container(border=True):
            st.markdown("#### 🏥 Store Profile & Audit Summary")
            st.caption(f"Status: **{pharmacy['status']}** | History Logs: **{len(hist_rows)}**")
            st.write(f"• Store Contact: `{pharmacy['contact_number']}`")
            st.write(f"• Owner Payment No.: `{user['mobile']}`")
            st.write(f"• Stock Logs Recorded: **{len(hist_rows)}**")
            if st.button("Open Pharmacy Profile →", key="dash_link_profile", type="secondary", width="stretch"):
                _nav_to("Pharmacy Profile")

    # Interactive Charts: Sales Performance + Stock Health Breakdown (without Expiry slice)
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
            st.info("Complete reservations or sales to view daily revenue trend.")

    with ch2:
        if enriched_inv:
            status_counts = {"In Stock": 0, "Low Stock": 0, "Low Stock (AI Alert)": 0, "Out of Stock": 0}
            for r in enriched_inv:
                status_counts[r["stock_status"]] = status_counts.get(r["stock_status"], 0) + 1
            st_df = pd.DataFrame([{"Status": k, "Medicines": v} for k, v in status_counts.items() if v > 0])
            fig_i = px.pie(
                st_df,
                names="Status",
                values="Medicines",
                hole=0.48,
                title="AI / ML Stock Health Summary",
                color_discrete_sequence=["#0E9F6E", "#F59E0B", "#0E5CD6", "#DC2626"],
            )
            fig_i.update_layout(template="plotly_white", font=dict(color="#0F172A"))
            st.plotly_chart(fig_i, width="stretch")
        else:
            st.info("Add medicines to view AI/ML stock health breakdown.")
