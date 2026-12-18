"""AI Stock-Out Prediction, Restock Purchase Recommendations, Seasonal Demand & Sales Analytics."""

from datetime import date, timedelta
from typing import Any

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from aiml.stock_prediction import predict_pharmacy_stockouts
from authentication.api_client import api_request
from pharmacy.inventory import get_pharmacy_inventory
from pharmacy.profile import render_pharmacy_selector
from pharmacy.sales import get_pharmacy_sales
from utils.helpers import dataframe_to_csv_bytes, dataframe_to_excel_bytes, format_inr
from utils.ui_components import render_callout, render_kpi_cards, render_section_header


def render_stock_prediction(user: dict[str, Any]) -> None:
    """Render AI Stock-Out Prediction, Recommended Purchase Qty, Seasonal Demand & Reports."""
    render_section_header(
        "📈 AI Stock-Out Prediction & Restock Planner",
        "Predict future medicine demand, identify shortages, detect seasonal patterns & generate purchase recommendations.",
    )
    pharmacy = render_pharmacy_selector(user["user_id"])
    if pharmacy is None:
        st.warning("Register a pharmacy first.")
        return

    render_callout(
        "Medicines with >= 7 sale days & >= 10 units use a Scikit-learn Ridge Regression demand model. "
        "Sparse-history items use a transparent DEMO ESTIMATE baseline.",
        kind="info",
        title="Model Transparency",
    )

    horizon = st.slider("Forecast Horizon (Days)", min_value=7, max_value=30, value=14, step=1)
    pharm_jwt = st.session_state.get("pharmacy_jwt", "")
    if pharm_jwt:
        pcode, pdata = api_request(
            "POST",
            f"/api/predictions?pharmacy_id={pharmacy['pharmacy_id']}&horizon_days={horizon}",
            jwt_token=pharm_jwt,
        )
        predictions = pdata.get("predictions", []) if pcode == 200 else predict_pharmacy_stockouts(pharmacy["pharmacy_id"], horizon_days=horizon)
    else:
        predictions = predict_pharmacy_stockouts(pharmacy["pharmacy_id"], horizon_days=horizon)
    if not predictions:
        st.info("Add inventory items to generate AI stock-out forecasts.")
        return

    summary_df = pd.DataFrame([
        {
            "Medicine": p["medicine_name"],
            "Current Stock": p["current_stock"],
            "Avg Daily Sales": p["avg_daily_sales"],
            f"Predicted {horizon}d Demand": round(sum(x["predicted_demand"] for x in p["forecast_series"]), 1),
            "Rec. Purchase Qty": p["recommended_purchase_qty"],
            "Days Until Stock-Out": p["days_until_stockout"],
            "Est. Stock-Out Date": p["estimated_stockout_date"],
            "Seasonal Pattern": p["seasonal_demand_tag"],
            "Risk Level": p["risk_level"],
            "Model / Basis": p["model_method"],
        }
        for p in predictions
    ])
    st.dataframe(summary_df, width="stretch", hide_index=True)

    rep1, rep2 = st.columns(2)
    with rep1:
        st.download_button(
            "📥 Export AI Forecast Report (CSV)",
            data=dataframe_to_csv_bytes(summary_df),
            file_name=f"ai_stock_forecast_{pharmacy['pharmacy_id']}.csv",
            mime="text/csv",
            width="stretch",
        )
    with rep2:
        st.download_button(
            "📊 Export AI Forecast Report (Excel)",
            data=dataframe_to_excel_bytes(summary_df, sheet_name="AIForecast"),
            file_name=f"ai_stock_forecast_{pharmacy['pharmacy_id']}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            width="stretch",
        )

    render_section_header("Inspect Medicine Demand, Seasonality & Restock Action")
    med_map = {p["inventory_id"]: p for p in predictions}
    selected_id = st.selectbox(
        "Inspect Medicine Forecast",
        options=list(med_map.keys()),
        format_func=lambda iid: f"{med_map[iid]['medicine_name']} — Risk: {med_map[iid]['risk_level']} | Buy Qty: {med_map[iid]['recommended_purchase_qty']}",
    )
    chosen = med_map[selected_id]

    risk_tone = "red" if chosen["risk_level"] in ("Critical", "High") else "amber" if chosen["risk_level"] == "Moderate" else "green"
    render_kpi_cards(
        [
            {"label": "Current Stock", "value": chosen["current_stock"], "tone": "blue"},
            {"label": "Avg Daily Sales", "value": chosen["avg_daily_sales"], "tone": "teal"},
            {"label": "Rec. Purchase Qty", "value": f"+{chosen['recommended_purchase_qty']} units", "tone": "green"},
            {"label": "Est. Stock-Out Date", "value": chosen["estimated_stockout_date"], "tone": "blue"},
            {"label": "Risk Level", "value": chosen["risk_level"], "tone": risk_tone},
        ],
        columns_per_row=5,
    )
    st.caption(f"**Model Basis:** {chosen['explanation']}")
    st.info(f"**Seasonal Demand Insight ({chosen['seasonal_demand_tag']}):** {chosen['seasonal_insight']}")

    if chosen["recommended_purchase_qty"] > 0:
        if st.button(
            f"💊 Restock (+{chosen['recommended_purchase_qty']} Units) in Medicine Management",
            type="primary",
            key="ai_restock_med_mgmt_btn",
        ):
            st.session_state["med_mgr_last_inv_id"] = chosen["inventory_id"]
            st.session_state["owner_nav"] = "Medicine Management"
            st.rerun()

    fig = go.Figure()
    if chosen["history_series"]:
        hist_df = pd.DataFrame(chosen["history_series"])
        fig.add_trace(
            go.Scatter(
                x=hist_df["date"],
                y=hist_df["actual_sales"],
                mode="lines+markers",
                name="Historical Daily Sales",
                line=dict(color="#0B5ED7", width=3),
            )
        )
    if chosen["forecast_series"]:
        fc_df = pd.DataFrame(chosen["forecast_series"])
        fig.add_trace(
            go.Scatter(
                x=fc_df["date"],
                y=fc_df["predicted_demand"],
                mode="lines+markers",
                name=f"Predicted Demand ({chosen['model_method']})",
                line=dict(color="#0D9488", width=3, dash="dash"),
            )
        )
    fig.update_layout(
        title=f"Daily Demand Forecast — {chosen['medicine_name']}",
        xaxis_title="Date",
        yaxis_title="Units / Day",
        template="plotly_white",
        font=dict(color="#0F172A", size=13),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
    )
    st.plotly_chart(fig, width="stretch")


def render_sales_analytics(user: dict[str, Any]) -> None:
    """Render Sales Analytics KPIs (Today/Weekly/Monthly), Daily/Weekly/Monthly charts, and Category Stock Analysis."""
    render_section_header("📊 Sales & Inventory Analytics", "Track daily, weekly & monthly revenue, top-selling medicines, and shelf valuation.")
    pharmacy = render_pharmacy_selector(user["user_id"])
    if pharmacy is None:
        st.warning("Register a pharmacy first.")
        return

    sales_rows = get_pharmacy_sales(pharmacy["pharmacy_id"])
    inv_rows = get_pharmacy_inventory(pharmacy["pharmacy_id"])

    today = date.today()
    today_str = today.strftime("%Y-%m-%d")
    week_ago = (today - timedelta(days=6)).strftime("%Y-%m-%d")
    month_prefix = today.strftime("%Y-%m")

    today_rev = sum(float(s["total_amount"]) for s in sales_rows if str(s["sale_date"]) == today_str)
    weekly_rev = sum(float(s["total_amount"]) for s in sales_rows if str(s["sale_date"]) >= week_ago)
    monthly_rev = sum(float(s["total_amount"]) for s in sales_rows if str(s["sale_date"]).startswith(month_prefix))
    inv_value = sum(int(i["quantity"]) * float(i["price"]) for i in inv_rows)

    render_kpi_cards(
        [
            {"label": "Today's Sales", "value": format_inr(today_rev), "tone": "blue"},
            {"label": "Weekly Sales", "value": format_inr(weekly_rev), "tone": "teal"},
            {"label": "Monthly Revenue", "value": format_inr(monthly_rev), "tone": "blue"},
            {"label": "Inventory Valuation", "value": format_inr(inv_value), "tone": "green"},
        ],
        columns_per_row=4,
    )

    if not sales_rows:
        st.info("No sales recorded yet. Record sales to unlock daily, weekly, and best-seller charts.")
    else:
        sales_df = pd.DataFrame(sales_rows)
        sales_df["sale_date_dt"] = pd.to_datetime(sales_df["sale_date"])
        sales_df["label"] = sales_df["medicine_name"] + " (" + sales_df["strength"] + ")"

        col_a, col_b = st.columns(2)
        with col_a:
            daily = sales_df.groupby("sale_date", as_index=False)["total_amount"].sum().sort_values("sale_date")
            fig_daily = px.line(daily, x="sale_date", y="total_amount", markers=True, title="Daily Sales Revenue (₹)")
            fig_daily.update_traces(line_color="#0B5ED7", line_width=3)
            fig_daily.update_layout(template="plotly_white", font=dict(color="#0F172A"), xaxis_title="Date", yaxis_title="Revenue (₹)")
            st.plotly_chart(fig_daily, width="stretch")

        with col_b:
            weekly = (
                sales_df.assign(week=sales_df["sale_date_dt"].dt.to_period("W").astype(str))
                .groupby("week", as_index=False)["total_amount"]
                .sum()
            )
            fig_week = px.bar(weekly, x="week", y="total_amount", title="Weekly Sales Revenue (₹)")
            fig_week.update_traces(marker_color="#0D9488")
            fig_week.update_layout(template="plotly_white", font=dict(color="#0F172A"), xaxis_title="Week", yaxis_title="Revenue (₹)")
            st.plotly_chart(fig_week, width="stretch")

        col_c, col_d = st.columns(2)
        with col_c:
            best_sellers = (
                sales_df.groupby("label", as_index=False)[["quantity_sold", "total_amount"]]
                .sum()
                .sort_values("quantity_sold", ascending=False)
                .head(10)
            )
            fig_best = px.bar(
                best_sellers,
                x="label",
                y="quantity_sold",
                color="total_amount",
                title="Best-Selling Medicines (Units Sold)",
                color_continuous_scale=["#93C5FD", "#0B5ED7"],
            )
            fig_best.update_layout(template="plotly_white", font=dict(color="#0F172A"), xaxis_title="Medicine", yaxis_title="Units Sold")
            st.plotly_chart(fig_best, width="stretch")

        with col_d:
            if inv_rows:
                idf = pd.DataFrame(inv_rows)
                idf["stock_val"] = idf["quantity"].astype(int) * idf["price"].astype(float)
                cat_df = idf.groupby("category", as_index=False)[["quantity", "stock_val"]].sum()
                fig_cat = px.pie(cat_df, names="category", values="stock_val", hole=0.45, title="Inventory Valuation by Category")
                fig_cat.update_layout(template="plotly_white", font=dict(color="#0F172A"))
                st.plotly_chart(fig_cat, width="stretch")

    st.markdown("#### Inventory Summary")
    if inv_rows:
        inv_df = pd.DataFrame([
            {
                "Medicine": f"{i['medicine_name']} ({i['strength']} · {i['dosage_form']})",
                "Category": i.get("category") or "General",
                "Batch": i["batch_number"],
                "Qty": i["quantity"],
                "Min Stock": i["min_stock_level"],
                "Sell Price": format_inr(i["price"]),
                "Stock Value": format_inr(int(i["quantity"]) * float(i["price"])),
            }
            for i in inv_rows
        ])
        st.dataframe(inv_df, width="stretch", hide_index=True)
