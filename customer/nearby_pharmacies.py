"""Nearby Pharmacies explorer with OpenStreetMap, Geopy distances, and manual location fallback."""

from html import escape
from typing import Any

import pandas as pd
import streamlit as st
from streamlit_folium import st_folium

from database.db import fetch_all
from utils.helpers import format_inr, format_timestamp_short
from utils.maps import (
    BENGALURU_LOCATIONS,
    DEFAULT_LOCATION,
    build_google_maps_url,
    build_osm_directions_url,
    compute_distance_km,
    create_pharmacies_map,
)
from utils.ui_components import render_callout, render_html, render_section_header


def render_nearby_pharmacies(user: dict[str, Any]) -> None:
    """Display approved active pharmacies with recorded inventory on OpenStreetMap."""
    render_section_header(
        "📍 Nearby Participating Pharmacies",
        "Interactive OpenStreetMap view and Geopy distance calculations across approved active pharmacies.",
    )
    render_callout(
        "Medicine availability may change. Please confirm stock with the pharmacy before travelling. "
        "Only approved, active pharmacies with recorded inventory are shown.",
        kind="warning",
        title="Availability Disclaimer",
    )

    loc_mode = st.radio(
        "Location Selection Mode",
        options=["Select Locality (Bengaluru Manual Fallback)", "Enter Custom Latitude / Longitude"],
        horizontal=True,
    )
    if loc_mode == "Select Locality (Bengaluru Manual Fallback)":
        chosen_loc = st.selectbox("Choose Your Area", options=list(BENGALURU_LOCATIONS.keys()), index=0)
        user_lat, user_lon = BENGALURU_LOCATIONS[chosen_loc]
    else:
        c1, c2 = st.columns(2)
        with c1:
            user_lat = st.number_input("Latitude", value=DEFAULT_LOCATION[0], format="%.6f")
        with c2:
            user_lon = st.number_input("Longitude", value=DEFAULT_LOCATION[1], format="%.6f")

    pharmacies = fetch_all(
        """
        SELECT
            p.pharmacy_id,
            p.name,
            p.address,
            p.city,
            p.contact_number,
            p.latitude,
            p.longitude,
            p.is_demo_data,
            COUNT(i.inventory_id) AS sku_count,
            COALESCE(SUM(i.quantity), 0) AS total_units,
            MAX(i.updated_at) AS last_stock_update
        FROM Pharmacies p
        INNER JOIN Users u ON u.user_id = p.owner_id
        INNER JOIN Inventory i ON i.pharmacy_id = p.pharmacy_id
        WHERE p.status = 'Approved'
          AND u.is_active = 1
          AND i.quantity > 0
        GROUP BY p.pharmacy_id
        """
    )

    if not pharmacies:
        st.info("No approved active pharmacies with recorded inventory were found.")
        return

    for ph in pharmacies:
        ph["distance_km"] = compute_distance_km(user_lat, user_lon, ph["latitude"], ph["longitude"])
    pharmacies.sort(key=lambda x: x["distance_km"])

    st.markdown("#### Interactive OpenStreetMap")
    fmap = create_pharmacies_map(user_lat, user_lon, pharmacies)
    st_folium(fmap, width=None, height=400, returned_objects=[])

    render_section_header("Participating Pharmacies & Recorded Stock")
    for ph in pharmacies:
        demo_badge = '<span class="mf-badge mf-badge-demo">DEMO DATA</span>' if ph["is_demo_data"] else ""
        with st.expander(
            f"{ph['name']} — {ph['distance_km']} km away · {ph['sku_count']} medicine(s) recorded",
            expanded=(ph == pharmacies[0]),
        ):
            render_html(
                f'<div class="mf-card" style="margin-bottom:0.5rem;">'
                f'<b>{escape(ph["name"])}</b> <span class="mf-badge mf-badge-approved">Approved</span> {demo_badge}<br/>'
                f'<span style="color:#334155;"><b>Address:</b> {escape(ph["address"])} &middot; <b>Contact:</b> {escape(ph["contact_number"])}</span><br/>'
                f'<span style="color:#334155;"><b>Distance:</b> {ph["distance_km"]} km (Geopy) &middot; <b>Last Update:</b> {escape(format_timestamp_short(ph["last_stock_update"]))}</span>'
                f'</div>'
            )
            d1, d2, d3 = st.columns([1, 1, 1.4])
            osm_url = build_osm_directions_url(user_lat, user_lon, ph["latitude"], ph["longitude"])
            gmap_url = build_google_maps_url(ph["latitude"], ph["longitude"], ph["name"])
            with d1:
                st.link_button("🧭 OSM Directions", osm_url, width="stretch")
            with d2:
                st.link_button("📍 Map Pin", gmap_url, width="stretch")

            inv_rows = fetch_all(
                """
                SELECT
                    i.inventory_id,
                    m.name AS Medicine,
                    m.strength AS Strength,
                    m.dosage_form AS Form,
                    i.quantity AS "Recorded Qty",
                    i.price AS Price,
                    i.updated_at AS "Updated"
                FROM Inventory i
                INNER JOIN Medicines m ON m.medicine_id = i.medicine_id
                WHERE i.pharmacy_id = ? AND i.quantity > 0
                ORDER BY m.name ASC, m.strength ASC
                """,
                (ph["pharmacy_id"],),
            )
            if inv_rows:
                with d3:
                    if st.button(f"Reserve from {ph['name']}", key=f"nearby_res_{ph['pharmacy_id']}", type="primary", width="stretch"):
                        st.session_state["reserve_pharmacy_id"] = ph["pharmacy_id"]
                        st.session_state["reserve_inventory_id"] = inv_rows[0]["inventory_id"]
                        st.session_state["cust_nav"] = "My Reservations"
                        st.rerun()

                df = pd.DataFrame(inv_rows)
                df["Price"] = df["Price"].apply(format_inr)
                df["Updated"] = df["Updated"].apply(format_timestamp_short)
                st.dataframe(df.drop(columns=["inventory_id"]), width="stretch", hide_index=True)
