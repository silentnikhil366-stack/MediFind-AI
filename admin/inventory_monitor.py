"""Admin Medicine Monitoring & Inventory Monitoring (read-only oversight)."""

from datetime import date, datetime, timedelta
from typing import Any

import pandas as pd
import streamlit as st

from database.db import fetch_all
from utils.helpers import format_inr, format_timestamp_short
from utils.ui_components import render_kpi_cards, render_section_header


def render_medicine_monitoring(admin_user: dict[str, Any]) -> None:
    """Monitor registered medicines, pharmacy availability, quantities, and price comparisons."""
    render_section_header("💊 Platform Medicine Monitoring", "Compare availability, quantities, and pricing across registered pharmacies.")
    search_q = st.text_input("Search Registered Medicines", placeholder="Type medicine name, strength, or manufacturer...")

    medicines = fetch_all(
        """
        SELECT
            m.*,
            COUNT(i.inventory_id) AS pharmacy_listings,
            COALESCE(SUM(i.quantity), 0) AS total_recorded_units,
            MIN(i.price) AS min_price,
            MAX(i.price) AS max_price
        FROM Medicines m
        LEFT JOIN Inventory i ON i.medicine_id = m.medicine_id
        GROUP BY m.medicine_id
        ORDER BY m.name ASC, m.strength ASC
        """
    )
    if search_q.strip():
        q = search_q.strip().lower()
        medicines = [
            m for m in medicines
            if q in m["name"].lower() or q in m["strength"].lower() or q in (m.get("kannada_name") or "").lower()
        ]

    if not medicines:
        st.info("No matching registered medicines found.")
        return

    df = pd.DataFrame([
        {
            "ID": m["medicine_id"],
            "Medicine": m["name"],
            "Kannada": m["kannada_name"],
            "Strength": m["strength"],
            "Form": m["dosage_form"],
            "Manufacturer": m["manufacturer"],
            "Pharmacies Listing": m["pharmacy_listings"],
            "Total Units": m["total_recorded_units"],
            "Min Price": format_inr(m["min_price"]) if m["min_price"] is not None else "N/A",
            "Max Price": format_inr(m["max_price"]) if m["max_price"] is not None else "N/A",
        }
        for m in medicines
    ])
    st.dataframe(df, width="stretch", hide_index=True)

    st.markdown("#### Compare Pharmacy Prices & Quantities by Medicine")
    med_map = {m["medicine_id"]: m for m in medicines}
    sel_mid = st.selectbox(
        "Select Medicine to Compare Across Pharmacies",
        options=list(med_map.keys()),
        format_func=lambda mid: f"{med_map[mid]['name']} ({med_map[mid]['strength']} · {med_map[mid]['dosage_form']})",
    )
    listings = fetch_all(
        """
        SELECT
            p.name AS Pharmacy,
            p.status AS "Pharmacy Status",
            i.batch_number AS Batch,
            i.quantity AS Quantity,
            i.price AS Price,
            i.expiry_date AS Expiry,
            i.updated_at AS "Last Updated"
        FROM Inventory i
        INNER JOIN Pharmacies p ON p.pharmacy_id = i.pharmacy_id
        WHERE i.medicine_id = ?
        ORDER BY i.price ASC
        """,
        (sel_mid,),
    )
    if not listings:
        st.info("No pharmacy currently records stock for this medicine.")
    else:
        ldf = pd.DataFrame(listings)
        ldf["Price"] = ldf["Price"].apply(format_inr)
        ldf["Last Updated"] = ldf["Last Updated"].apply(format_timestamp_short)
        st.dataframe(ldf, width="stretch", hide_index=True)


def render_inventory_monitoring(admin_user: dict[str, Any]) -> None:
    """Monitor low-stock, expired/near-expiry, and outdated pharmacy inventory (read-only)."""
    render_section_header(
        "📋 Inventory Health & Expiry Monitoring (Read-Only)",
        "Identify low-stock warnings, near-expiry batches, and stale inventory timestamps without altering store quantities.",
    )

    rows = fetch_all(
        """
        SELECT
            i.*,
            p.name AS pharmacy_name,
            p.status AS pharmacy_status,
            m.name AS medicine_name,
            m.strength,
            m.dosage_form
        FROM Inventory i
        INNER JOIN Pharmacies p ON p.pharmacy_id = i.pharmacy_id
        INNER JOIN Medicines m ON m.medicine_id = i.medicine_id
        ORDER BY i.updated_at ASC
        """
    )
    if not rows:
        st.info("No inventory records on the platform.")
        return

    today = date.today()
    near_exp_cutoff = (today + timedelta(days=30)).strftime("%Y-%m-%d")
    today_str = today.strftime("%Y-%m-%d")
    stale_cutoff = (datetime.now() - timedelta(days=14)).strftime("%Y-%m-%d %H:%M:%S")

    low_stock = [r for r in rows if int(r["quantity"]) <= int(r["min_stock_level"])]
    expired_or_near = [r for r in rows if r["expiry_date"] <= near_exp_cutoff]
    outdated_rows = [r for r in rows if r["updated_at"] <= stale_cutoff]

    render_kpi_cards(
        [
            {"label": "Low-Stock Items", "value": len(low_stock), "tone": "amber" if low_stock else "green"},
            {"label": "Expired / Near-Expiry (<=30d)", "value": len(expired_or_near), "tone": "red" if expired_or_near else "green"},
            {"label": "Outdated Updates (>14 days)", "value": len(outdated_rows), "tone": "blue"},
        ],
        columns_per_row=3,
    )

    tab1, tab2, tab3 = st.tabs(["Low-Stock Medicines", "Expired & Near-Expiry", "Outdated Inventory Updates"])

    with tab1:
        if not low_stock:
            st.success("No low-stock medicines across monitored pharmacies.")
        else:
            st.dataframe(
                pd.DataFrame([
                    {
                        "Pharmacy": r["pharmacy_name"],
                        "Status": r["pharmacy_status"],
                        "Medicine": f"{r['medicine_name']} ({r['strength']} · {r['dosage_form']})",
                        "Qty": r["quantity"],
                        "Min Stock": r["min_stock_level"],
                        "Updated": format_timestamp_short(r["updated_at"]),
                    }
                    for r in low_stock
                ]),
                width="stretch",
                hide_index=True,
            )

    with tab2:
        if not expired_or_near:
            st.success("No expired or near-expiry batches detected.")
        else:
            st.dataframe(
                pd.DataFrame([
                    {
                        "Pharmacy": r["pharmacy_name"],
                        "Medicine": f"{r['medicine_name']} ({r['strength']})",
                        "Batch": r["batch_number"],
                        "Expiry Date": r["expiry_date"],
                        "State": "EXPIRED" if r["expiry_date"] < today_str else "Near Expiry (<=30d)",
                        "Recorded Qty": r["quantity"],
                    }
                    for r in expired_or_near
                ]),
                width="stretch",
                hide_index=True,
            )

    with tab3:
        if not outdated_rows:
            st.success("All pharmacy inventories have been updated within the past 14 days.")
        else:
            st.dataframe(
                pd.DataFrame([
                    {
                        "Pharmacy": r["pharmacy_name"],
                        "Pharmacy Status": r["pharmacy_status"],
                        "Medicine": f"{r['medicine_name']} ({r['strength']})",
                        "Qty": r["quantity"],
                        "Last Updated": format_timestamp_short(r["updated_at"]),
                    }
                    for r in outdated_rows
                ]),
                width="stretch",
                hide_index=True,
            )
