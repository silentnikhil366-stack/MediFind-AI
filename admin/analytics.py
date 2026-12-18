"""Admin Reports, Platform Analytics Charts, and CSV/Excel Exports."""

from typing import Any

import pandas as pd
import plotly.express as px
import streamlit as st

from database.db import fetch_all
from utils.helpers import dataframe_to_csv_bytes, dataframe_to_excel_bytes
from utils.ui_components import render_callout, render_section_header


def render_admin_analytics(admin_user: dict[str, Any]) -> None:
    """Render platform-wide trend charts and downloadable CSV/Excel reports."""
    render_section_header("📊 Reports & Platform Analytics", "Interactive marketplace trends, search demand, and downloadable CSV/Excel reports.")
    render_callout(
        "Reports include live operational records alongside seeded sample records clearly tagged as DEMO DATA.",
        kind="info",
        title="Data Origin Note",
    )

    customers = fetch_all("SELECT user_id, created_at, is_demo_data FROM Users WHERE role = 'customer'")
    pharmacies = fetch_all("SELECT pharmacy_id, name, status, created_at, is_demo_data FROM Pharmacies")
    search_logs = fetch_all(
        """
        SELECT s.*, m.name AS med_name, m.strength AS med_strength
        FROM Medicine_Search_Logs s
        LEFT JOIN Medicines m ON m.medicine_id = s.matched_medicine_id
        """
    )
    for row in search_logs:
        row["medicine_label"] = (
            f"{row['med_name']} {row['med_strength']}".strip()
            if row.get("med_name")
            else row.get("normalized_query", "")
        )
    reservations = fetch_all(
        """
        SELECT
            r.reservation_id,
            r.status,
            r.total_amount,
            r.created_at,
            r.is_demo_data,
            p.name AS pharmacy_name,
            m.name AS med_name,
            m.strength AS med_strength,
            ri.quantity
        FROM Reservations r
        INNER JOIN Pharmacies p ON p.pharmacy_id = r.pharmacy_id
        INNER JOIN Reservation_Items ri ON ri.reservation_id = r.reservation_id
        INNER JOIN Medicines m ON m.medicine_id = ri.medicine_id
        """
    )
    for row in reservations:
        row["medicine_label"] = f"{row['med_name']} {row['med_strength']}".strip()
    activity_logs = fetch_all("SELECT log_id, actor_name, actor_role, activity_type, description, created_at FROM Activity_Logs ORDER BY created_at DESC")
    inventory = fetch_all(
        """
        SELECT
            p.name AS pharmacy_name,
            m.name AS med_name,
            m.strength AS med_strength,
            i.quantity,
            i.price,
            i.updated_at,
            i.is_demo_data
        FROM Inventory i
        INNER JOIN Pharmacies p ON p.pharmacy_id = i.pharmacy_id
        INNER JOIN Medicines m ON m.medicine_id = i.medicine_id
        """
    )
    for row in inventory:
        row["medicine_label"] = f"{row['med_name']} {row['med_strength']}".strip()

    c1, c2 = st.columns(2)
    with c1:
        if customers:
            cdf = pd.DataFrame(customers)
            cdf["date"] = pd.to_datetime(cdf["created_at"]).dt.strftime("%Y-%m-%d")
            ctrend = cdf.groupby("date", as_index=False)["user_id"].count().rename(columns={"user_id": "Registrations"})
            fig1 = px.line(ctrend, x="date", y="Registrations", markers=True, title="Customer Registration Trends")
            fig1.update_traces(line_color="#0B5ED7", line_width=3)
            fig1.update_layout(template="plotly_white", font=dict(color="#0F172A"))
            st.plotly_chart(fig1, width="stretch")
    with c2:
        if pharmacies:
            pdf = pd.DataFrame(pharmacies)
            pdf["date"] = pd.to_datetime(pdf["created_at"]).dt.strftime("%Y-%m-%d")
            ptrend = pdf.groupby("date", as_index=False)["pharmacy_id"].count().rename(columns={"pharmacy_id": "Registrations"})
            fig2 = px.bar(ptrend, x="date", y="Registrations", title="Pharmacy Registration Trends")
            fig2.update_traces(marker_color="#0D9488")
            fig2.update_layout(template="plotly_white", font=dict(color="#0F172A"))
            st.plotly_chart(fig2, width="stretch")

    c3, c4 = st.columns(2)
    with c3:
        if search_logs:
            sdf = pd.DataFrame(search_logs)
            top_s = sdf.groupby("medicine_label", as_index=False)["search_id"].count().rename(columns={"search_id": "Searches"}).sort_values("Searches", ascending=False).head(8)
            fig3 = px.bar(top_s, x="medicine_label", y="Searches", title="Most Searched Medicines")
            fig3.update_traces(marker_color="#0B5ED7")
            fig3.update_layout(template="plotly_white", font=dict(color="#0F172A"), xaxis_title="Medicine / Query")
            st.plotly_chart(fig3, width="stretch")
    with c4:
        if reservations:
            rdf = pd.DataFrame(reservations)
            top_r = rdf.groupby("medicine_label", as_index=False)["quantity"].sum().sort_values("quantity", ascending=False).head(8)
            fig4 = px.bar(top_r, x="medicine_label", y="quantity", title="Most Reserved Medicines (Units)")
            fig4.update_traces(marker_color="#0D9488")
            fig4.update_layout(template="plotly_white", font=dict(color="#0F172A"), xaxis_title="Medicine", yaxis_title="Units Reserved")
            st.plotly_chart(fig4, width="stretch")

    c5, c6 = st.columns(2)
    with c5:
        if inventory:
            idf = pd.DataFrame(inventory)
            part = idf.groupby("pharmacy_name", as_index=False)["quantity"].sum().rename(columns={"quantity": "Recorded Stock Units"})
            fig5 = px.bar(part, x="pharmacy_name", y="Recorded Stock Units", title="Pharmacy Participation (Stock Units)")
            fig5.update_traces(marker_color="#0284C7")
            fig5.update_layout(template="plotly_white", font=dict(color="#0F172A"), xaxis_title="Pharmacy")
            st.plotly_chart(fig5, width="stretch")
    with c6:
        if reservations:
            rdf = pd.DataFrame(reservations)
            dist = rdf.groupby("status", as_index=False)["reservation_id"].count().rename(columns={"reservation_id": "Count"})
            fig6 = px.pie(
                dist,
                names="status",
                values="Count",
                title="Reservation Status Distribution",
                hole=0.45,
                color_discrete_sequence=["#0B5ED7", "#0D9488", "#059669", "#F59E0B", "#DC2626"],
            )
            fig6.update_layout(template="plotly_white", font=dict(color="#0F172A"))
            st.plotly_chart(fig6, width="stretch")

    c7, c8 = st.columns(2)
    with c7:
        if activity_logs:
            adf = pd.DataFrame(activity_logs)
            adf["date"] = pd.to_datetime(adf["created_at"]).dt.strftime("%Y-%m-%d")
            act_daily = adf.groupby("date", as_index=False)["log_id"].count().rename(columns={"log_id": "Activities"})
            fig7 = px.area(act_daily, x="date", y="Activities", title="Daily Platform Activity")
            fig7.update_traces(line_color="#0B5ED7")
            fig7.update_layout(template="plotly_white", font=dict(color="#0F172A"))
            st.plotly_chart(fig7, width="stretch")
    with c8:
        if inventory:
            idf = pd.DataFrame(inventory)
            idf["update_day"] = pd.to_datetime(idf["updated_at"]).dt.strftime("%Y-%m-%d")
            inv_trend = idf.groupby("update_day", as_index=False)["quantity"].sum().rename(columns={"quantity": "Stock Units Updated"})
            fig8 = px.bar(inv_trend, x="update_day", y="Stock Units Updated", title="Inventory Availability Update Trend")
            fig8.update_traces(marker_color="#0D9488")
            fig8.update_layout(template="plotly_white", font=dict(color="#0F172A"))
            st.plotly_chart(fig8, width="stretch")

    st.divider()
    render_section_header("Export Platform Reports (CSV & Excel)")
    report_choice = st.selectbox(
        "Select Report Dataset",
        options=["Activity Logs", "Reservation Summary", "Inventory Snapshot", "Medicine Search Logs"],
    )

    if report_choice == "Activity Logs":
        export_df = pd.DataFrame(activity_logs)
    elif report_choice == "Reservation Summary":
        export_df = pd.DataFrame(reservations)
        if not export_df.empty:
            export_df["data_origin"] = export_df["is_demo_data"].map({1: "DEMO DATA", 0: "LIVE DATA"})
    elif report_choice == "Inventory Snapshot":
        export_df = pd.DataFrame(inventory)
        if not export_df.empty:
            export_df["data_origin"] = export_df["is_demo_data"].map({1: "DEMO DATA", 0: "LIVE DATA"})
    else:
        export_df = pd.DataFrame(search_logs)
        if not export_df.empty:
            export_df["data_origin"] = export_df["is_demo_data"].map({1: "DEMO DATA", 0: "LIVE DATA"})

    if export_df.empty:
        st.info("No records available in this report dataset yet.")
    else:
        st.dataframe(export_df.head(20), width="stretch", hide_index=True)
        d1, d2 = st.columns(2)
        slug = report_choice.lower().replace(" ", "_")
        with d1:
            st.download_button(
                "Download CSV Report",
                data=dataframe_to_csv_bytes(export_df),
                file_name=f"medifind_{slug}.csv",
                mime="text/csv",
                width="stretch",
            )
        with d2:
            st.download_button(
                "Download Excel (.xlsx) Report",
                data=dataframe_to_excel_bytes(export_df, sheet_name=report_choice),
                file_name=f"medifind_{slug}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                width="stretch",
            )
