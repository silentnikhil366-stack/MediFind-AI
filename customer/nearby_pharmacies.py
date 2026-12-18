"""Nearby Pharmacies explorer with Live GPS, Google Maps / OpenStreetMap, Geopy distances, and Area/PIN filters."""

from html import escape
from typing import Any

import pandas as pd
import streamlit as st

from database.db import fetch_all
from utils.config import get_google_maps_api_key
from utils.helpers import format_inr, format_timestamp_short
from utils.live_gps_component import render_gps_locator_widget, render_interactive_map_widget
from utils.maps import (
    BENGALURU_LOCATIONS,
    DEFAULT_LOCATION,
    build_google_directions_url,
    clear_user_location_consent,
    combine_nearby_pharmacies,
    discover_real_pharmacies_within_radius,
    fetch_route_directions,
    geocode_area_city_or_pin,
    save_user_location_consent,
    search_nearby_pharmacies_db,
)
from utils.ui_components import render_callout, render_html, render_section_header


def render_nearby_pharmacies(user: dict[str, Any]) -> None:
    """Display approved active pharmacies with Live GPS, Google Maps / OSM, Area/PIN search, and m/km distances."""
    render_section_header(
        "📍 Nearby Participating Pharmacies",
        "Live GPS detection, Google Maps integration, Area/City/PIN search, and distance-sorted pharmacies.",
    )
    render_callout(
        "Medicine availability may change. Please confirm stock with the pharmacy before travelling. "
        "Only approved, active pharmacies with recorded inventory are shown.",
        kind="warning",
        title="Availability Disclaimer",
    )

    gps_state = st.session_state.setdefault("nearby_gps_state", {})
    save_consent = st.checkbox(
        "Save my GPS location cleanly during this session (requires location permission)",
        value=bool(st.session_state.get("nearby_gps_consent", False)),
        key="nearby_gps_consent",
    )
    gps_evt = render_gps_locator_widget(
        key="nearby_page_gps",
        lat=gps_state.get("lat"),
        lon=gps_state.get("lon"),
        accuracy=float(gps_state.get("accuracy") or 0.0),
        permission_granted=bool(gps_state.get("permission_granted", False)),
        source=str(gps_state.get("source") or "preset"),
        area_label=str(gps_state.get("area_label") or ""),
        error_message=str(gps_state.get("error_message") or ""),
        auto_watch=bool(gps_state.get("auto_watch", False)),
        auto_fetch_if_granted=True,
        save_consent=save_consent,
    )
    if isinstance(gps_evt, dict) and gps_evt.get("nonce") != st.session_state.get("nearby_gps_nonce"):
        st.session_state["nearby_gps_nonce"] = gps_evt.get("nonce")
        act = str(gps_evt.get("action") or "")
        if act in ("detect", "refresh", "auto_gps", "watch") and gps_evt.get("lat") is not None:
            st.session_state["nearby_gps_state"] = {
                "permission_granted": True,
                "lat": float(gps_evt["lat"]),
                "lon": float(gps_evt["lon"]),
                "accuracy": float(gps_evt.get("accuracy") or 0.0),
                "source": "gps",
                "area_label": "Live GPS Location",
                "error_message": "",
                "auto_watch": bool(gps_state.get("auto_watch", False)),
            }
            if save_consent:
                save_user_location_consent(
                    user_id=int(user["user_id"]),
                    permission_granted=True,
                    latitude=float(gps_evt["lat"]),
                    longitude=float(gps_evt["lon"]),
                    accuracy_meters=float(gps_evt.get("accuracy") or 0.0),
                    source="gps",
                    area_label="Live GPS Location",
                )
            st.rerun()
        elif act == "clear":
            st.session_state["nearby_gps_state"] = {}
            clear_user_location_consent(int(user["user_id"]))
            st.rerun()
        elif act == "toggle_watch":
            gps_state["auto_watch"] = bool(gps_evt.get("auto_watch", False))
        elif "error" in act or act == "unsupported":
            gps_state["permission_granted"] = bool(gps_evt.get("permission_granted", False))
            gps_state["error_message"] = str(gps_evt.get("error_message") or "GPS unavailable.")
            if gps_evt.get("error_code") == 1:
                clear_user_location_consent(int(user["user_id"]))

    f1, f2, f3, f4 = st.columns([2.0, 1.3, 1.1, 1.1])
    with f1:
        area_pin = st.text_input("Search by Area, City or PIN Code", placeholder="e.g., 560038, Indiranagar, Bengaluru", key="nearby_area_pin")
    with f2:
        preset = st.selectbox("Or Locality Preset", options=["Active GPS / Custom", *BENGALURU_LOCATIONS.keys()], key="nearby_preset")
    with f3:
        radius_lbl = st.selectbox("Radius (Max 5 km)", options=["1 km", "2 km", "5 km"], index=2, key="nearby_radius")
    with f4:
        sort_lbl = st.selectbox("Sort By", options=["Nearest Distance", "Most Stock", "Pharmacy Name"], key="nearby_sort")

    radius_val = {"1 km": 1.0, "2 km": 2.0, "5 km": 5.0}.get(radius_lbl, 5.0)
    sort_key = {"Nearest Distance": "nearest", "Most Stock": "stock", "Pharmacy Name": "name"}[sort_lbl]

    if area_pin.strip():
        ok_g, _, gloc = geocode_area_city_or_pin(area_pin.strip())
        if ok_g and gloc:
            user_lat, user_lon = float(gloc["latitude"]), float(gloc["longitude"])
            active_label = gloc["label"]
        else:
            user_lat = float(gps_state.get("lat") or DEFAULT_LOCATION[0])
            user_lon = float(gps_state.get("lon") or DEFAULT_LOCATION[1])
            active_label = area_pin.strip()
    elif preset != "Active GPS / Custom":
        user_lat, user_lon = BENGALURU_LOCATIONS[preset]
        active_label = preset
    elif gps_state.get("permission_granted") and gps_state.get("lat") is not None:
        user_lat, user_lon = float(gps_state["lat"]), float(gps_state["lon"])
        active_label = "Live GPS Location"
    else:
        user_lat, user_lon = DEFAULT_LOCATION
        active_label = "Bengaluru Central (Fallback)"

    db_pharmacies = search_nearby_pharmacies_db(
        user_lat=user_lat,
        user_lon=user_lon,
        radius_km=radius_val,
        area_or_pin="",
        only_with_stock=True,
        sort_by=sort_key,
    )
    disc_res = discover_real_pharmacies_within_radius(
        user_lat=user_lat,
        user_lon=user_lon,
        radius_km=radius_val,
        area_or_pin=area_pin.strip() if area_pin.strip() and not (area_pin.strip().isdigit() and len(area_pin.strip()) == 6) else "",
    )
    pharmacies = combine_nearby_pharmacies(
        db_pharmacies=db_pharmacies,
        discovered_pharmacies=disc_res.get("pharmacies", []),
        radius_km=radius_val,
        sort_by=sort_key,
    )

    active_route = st.session_state.get("nearby_active_route")
    render_interactive_map_widget(
        key="nearby_gmap",
        api_key=get_google_maps_api_key(),
        center_lat=user_lat,
        center_lon=user_lon,
        pharmacies=pharmacies,
        accuracy_meters=float(gps_state.get("accuracy") or 0.0),
        user_label=active_label,
        route=active_route,
        height=400,
    )
    if disc_res.get("warning"):
        st.warning(disc_res["warning"])

    if not pharmacies:
        st.info(f"No pharmacies found strictly within {radius_lbl} of {active_label}.")
        return

    render_section_header(f"Pharmacies Within {radius_lbl} ({len(pharmacies)})")
    for ph in pharmacies:
        is_partner = bool(ph.get("is_registered_partner", True))
        demo_badge = '<span class="mf-badge mf-badge-demo">DEMO DATA</span>' if ph.get("is_demo_data") else ""
        src_badge = '<span class="mf-badge mf-badge-approved">Approved</span>' if is_partner else f'<span class="mf-badge mf-badge-demo">{escape(str(ph.get("source") or "Discovered"))}</span>'
        with st.expander(
            f"{ph['name']} — {ph['distance_label']} away" + (f" · {ph['sku_count']} medicine(s) recorded" if is_partner else ""),
            expanded=(ph == pharmacies[0]),
        ):
            render_html(
                f'<div class="mf-card" style="margin-bottom:0.5rem;">'
                f'<b>{escape(ph["name"])}</b> {src_badge} {demo_badge}<br/>'
                f'<span style="color:#334155;"><b>Address:</b> {escape(ph["address"])} &middot; <b>PIN:</b> {escape(ph.get("pincode") or "N/A")} &middot; <b>Contact:</b> {escape(ph["contact_number"])}</span><br/>'
                f'<span style="color:#334155;"><b>Distance:</b> {escape(ph["distance_label"])}'
                + (f' &middot; <b>Last Update:</b> {escape(format_timestamp_short(ph["last_stock_update"]))}' if is_partner else "")
                + '</span></div>'
            )
            d1, d2, d3 = st.columns([1.1, 1.1, 1.3])
            gdir_url = build_google_directions_url(user_lat, user_lon, float(ph["latitude"]), float(ph["longitude"]))
            with d1:
                st.link_button("🧭 Get Directions", gdir_url, width="stretch")
            with d2:
                if st.button("🛣️ Show Route on Map", key=f"nearby_route_{ph['pharmacy_id']}", width="stretch"):
                    rte = fetch_route_directions(user_lat, user_lon, float(ph["latitude"]), float(ph["longitude"]))
                    rte["pharmacy_id"] = int(ph["pharmacy_id"])
                    rte["dest_lat"] = float(ph["latitude"])
                    rte["dest_lon"] = float(ph["longitude"])
                    st.session_state["nearby_active_route"] = rte
                    st.rerun()

            if is_partner:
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
