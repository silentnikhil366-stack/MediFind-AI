"""Customer Smart Medicine Search UI (English, Kannada, RapidFuzz)."""

from html import escape
from typing import Any

import pandas as pd
import streamlit as st

from aiml.smart_search import get_autocomplete_suggestions, search_medicines
from database.db import fetch_all
from utils.helpers import format_inr, format_timestamp_short
from utils.maps import BENGALURU_LOCATIONS, DEFAULT_LOCATION
from utils.ui_components import render_callout, render_html, render_section_header


def render_medicine_search(user: dict[str, Any]) -> None:
    """Render Smart Medicine Search supporting English, Kannada, spelling correction, and strict strength separation."""
    render_section_header(
        "🔍 Smart Medicine Search (English & ಕನ್ನಡ)",
        "Automatic RapidFuzz typo correction, brand aliases, and distinct strength/dosage form listings across approved pharmacies.",
    )
    render_callout(
        "Medicine availability may change. Please confirm stock with the pharmacy before travelling. "
        "Different strengths (e.g., 500 mg vs 650 mg) and dosage forms are always shown separately.",
        kind="warning",
        title="Important",
    )

    prefill = st.session_state.pop("prefill_search_query", "")
    if prefill:
        st.session_state["cust_search_input"] = prefill

    col_loc1, col_loc2 = st.columns([2, 1.2], vertical_alignment="bottom")
    with col_loc1:
        loc_name = st.selectbox(
            "Your Reference Location (for Distance)",
            options=list(BENGALURU_LOCATIONS.keys()),
            index=0,
            key="search_ref_loc",
        )
        user_lat, user_lon = BENGALURU_LOCATIONS.get(loc_name, DEFAULT_LOCATION)
    with col_loc2:
        render_html(
            '<div class="mf-callout-info">Supports typos (<code>Paracetmol</code>), brands (<code>Dolo 650</code>), and Kannada (<code>ಪ್ಯಾರಸಿಟಮಾಲ್</code>).</div>'
        )

    query = st.text_input(
        "Search Medicine Name / Strength / Kannada Term",
        placeholder="Try: Paracetmol, Paracetamol 650, Dolo 500, Cetirizine, ಪ್ಯಾರಸಿಟಮಾಲ್, ಕೆಮ್ಮು",
        key="cust_search_input",
    )

    from aiml.smart_search import suggest_medicine_spelling
    from utils.maps import build_google_maps_url, build_osm_directions_url, compute_distance_km

    clean_query = query.strip()
    suggested_name, suggested_score = suggest_medicine_spelling(clean_query) if clean_query else (None, 0.0)
    if suggested_name:
        st.info(
            f"Spelling suggestion: showing fuzzy matches for **{suggested_name}** "
            f"(RapidFuzz score: {suggested_score}%)."
        )

    strengths = ["All"] + [r["strength"] for r in fetch_all("SELECT DISTINCT strength FROM Medicines ORDER BY strength")]
    forms = ["All"] + [r["dosage_form"] for r in fetch_all("SELECT DISTINCT dosage_form FROM Medicines ORDER BY dosage_form")]

    f1, f2 = st.columns(2)
    with f1:
        strength_filter = st.selectbox("Filter by Strength", options=strengths, key="cust_strength_filter")
    with f2:
        form_filter = st.selectbox("Filter by Dosage Form", options=forms, key="cust_form_filter")

    # Build distinct catalog choices (never merging strengths or dosage forms)
    candidate_meds: list[dict] = []
    if clean_query:
        raw_suggestions = get_autocomplete_suggestions(clean_query, limit=12)
        if suggested_name:
            raw_suggestions = raw_suggestions + get_autocomplete_suggestions(suggested_name, limit=12)
        seen_ids: set[int] = set()
        strong_matches = [item for item in raw_suggestions if float(item.get("match_score", 0.0)) >= 60.0]
        source_items = strong_matches if strong_matches else raw_suggestions
        for item in source_items:
            mid = int(item["medicine_id"])
            if mid not in seen_ids:
                seen_ids.add(mid)
                candidate_meds.append(item)
    else:
        candidate_meds = fetch_all(
            """
            SELECT medicine_id, name, kannada_name, aliases, strength, dosage_form, category, requires_prescription,
                   100.0 AS match_score
            FROM Medicines
            ORDER BY name ASC, strength ASC, dosage_form ASC
            """
        )

    if strength_filter != "All":
        candidate_meds = [m for m in candidate_meds if m["strength"] == strength_filter]
    if form_filter != "All":
        candidate_meds = [m for m in candidate_meds if m["dosage_form"] == form_filter]

    if candidate_meds:
        if clean_query:
            sug_labels = [f"{m['name']} — {m['strength']} ({m['dosage_form']})" for m in candidate_meds[:6]]
            st.caption("Matching suggestions (distinct strength & dosage form): " + " | ".join(sug_labels))

        option_map: dict[str, dict] = {}
        option_labels: list[str] = []
        for m in candidate_meds:
            label = f"{m['name']} — {m['strength']} ({m['dosage_form']})"
            if label not in option_map:
                option_map[label] = m
                option_labels.append(label)

        if st.session_state.get("cust_selected_med_label") not in option_map:
            st.session_state["cust_selected_med_label"] = option_labels[0]

        selected_med_label = st.selectbox(
            "Select Medicine (Strength & Dosage Form)",
            options=option_labels,
            key="cust_selected_med_label",
            help="Each strength and dosage form (e.g., 500 mg vs 650 mg, Tablet vs Syrup) is kept separate.",
        )
        selected_med = option_map[selected_med_label]
        selected_med_id = int(selected_med["medicine_id"])
    else:
        selected_med = None
        selected_med_id = None
        st.selectbox(
            "Select Medicine (Strength & Dosage Form)",
            options=["No matching catalog medicine found"],
            disabled=True,
            key="cust_selected_med_empty",
        )

    # Clearly visible action button directly below the medicine selection field
    find_clicked = st.button(
        "🔍  Find Nearby Pharmacies",
        key="btn_find_nearby_pharmacies",
        type="primary",
        width="stretch",
    )

    search_signature = (
        f"{clean_query.lower()}::{selected_med_id}::{strength_filter}::{form_filter}::"
        f"{round(float(user_lat), 4)}::{round(float(user_lon), 4)}"
    )
    if find_clicked:
        st.session_state["med_search_active_sig"] = search_signature
        st.session_state["search_detail_inv_id"] = None
        st.session_state["search_alt_detail_pharm_id"] = None
        log_q = clean_query or (selected_med["name"] if selected_med else "")
        if log_q:
            search_medicines(
                query=log_q,
                user_lat=user_lat,
                user_lon=user_lon,
                strength_filter=selected_med["strength"] if selected_med else strength_filter,
                dosage_form_filter=selected_med["dosage_form"] if selected_med else form_filter,
                user_id=user["user_id"],
                log_search=True,
            )

    if st.session_state.get("med_search_active_sig") != search_signature:
        st.caption(
            "Select the exact medicine, strength, and dosage form above, then click **Find Nearby Pharmacies** to view available pharmacies."
        )
        return

    st.info("ℹ️ Medicine availability may change. Please confirm stock with the pharmacy before travelling.")

    results: list[dict] = []
    if selected_med_id is not None:
        rows = fetch_all(
            """
            SELECT
                i.inventory_id,
                i.pharmacy_id,
                i.medicine_id,
                i.batch_number,
                i.expiry_date,
                i.quantity,
                i.price,
                i.min_stock_level,
                i.updated_at AS last_inventory_update,
                i.is_demo_data AS inventory_is_demo,
                m.name AS medicine_name,
                m.kannada_name,
                m.aliases,
                m.strength,
                m.dosage_form,
                m.manufacturer,
                m.category,
                m.requires_prescription,
                p.name AS pharmacy_name,
                p.address AS pharmacy_address,
                p.contact_number,
                p.latitude,
                p.longitude,
                p.status AS pharmacy_status,
                p.is_demo_data AS pharmacy_is_demo
            FROM Inventory i
            INNER JOIN Medicines m ON m.medicine_id = i.medicine_id
            INNER JOIN Pharmacies p ON p.pharmacy_id = i.pharmacy_id
            INNER JOIN Users u ON u.user_id = p.owner_id
            WHERE p.status = 'Approved'
              AND u.is_active = 1
              AND i.medicine_id = ?
              AND i.quantity > 0
            """,
            (selected_med_id,),
        )
        for row in rows:
            row["distance_km"] = compute_distance_km(
                float(user_lat),
                float(user_lon),
                float(row["latitude"]),
                float(row["longitude"]),
            )
            results.append(row)
        results.sort(key=lambda r: (r["distance_km"], float(r["price"])))

    if not results:
        target_desc = (
            f"{selected_med['name']} — {selected_med['strength']} ({selected_med['dosage_form']})"
            if selected_med is not None
            else (clean_query or "your search")
        )
        st.warning(
            f"No matching medicine availability found in approved active pharmacies for **{target_desc}**."
        )
        st.info(
            "MediFind AI does not recommend automatic medicine substitutions. Please consult a doctor or pharmacist before changing medicines. "
            "Below are nearby search alternatives and approved pharmacies you can explore."
        )

        st.markdown("#### Alternative Searches")
        alt_meds = fetch_all(
            """
            SELECT m.medicine_id, m.name, m.strength, m.dosage_form, COUNT(DISTINCT i.pharmacy_id) AS pharm_count
            FROM Inventory i
            INNER JOIN Medicines m ON m.medicine_id = i.medicine_id
            INNER JOIN Pharmacies p ON p.pharmacy_id = i.pharmacy_id
            INNER JOIN Users u ON u.user_id = p.owner_id
            WHERE p.status = 'Approved' AND u.is_active = 1 AND i.quantity > 0
            GROUP BY m.medicine_id
            ORDER BY pharm_count DESC, m.name ASC
            LIMIT 6
            """
        )
        if alt_meds:
            alt_cols = st.columns(min(len(alt_meds), 3))
            for idx, am in enumerate(alt_meds):
                with alt_cols[idx % 3]:
                    if st.button(
                        f"🔎 {am['name']} ({am['strength']})",
                        key=f"alt_search_chip_{idx}",
                        type="secondary",
                        width="stretch",
                    ):
                        st.session_state["prefill_search_query"] = am["name"]
                        st.session_state["cust_selected_med_label"] = f"{am['name']} — {am['strength']} ({am['dosage_form']})"
                        st.session_state["med_search_active_sig"] = None
                        st.rerun()

        st.markdown("#### Nearby Approved Pharmacies")
        alt_pharmacies = fetch_all(
            """
            SELECT p.pharmacy_id, p.name, p.address, p.contact_number, p.latitude, p.longitude,
                   p.is_demo_data, COUNT(i.inventory_id) AS available_skus, COALESCE(SUM(i.quantity), 0) AS total_units
            FROM Pharmacies p
            INNER JOIN Users u ON u.user_id = p.owner_id
            INNER JOIN Inventory i ON i.pharmacy_id = p.pharmacy_id
            WHERE p.status = 'Approved' AND u.is_active = 1 AND i.quantity > 0
            GROUP BY p.pharmacy_id
            """
        )
        for ph in alt_pharmacies:
            ph["distance_km"] = compute_distance_km(
                float(user_lat),
                float(user_lon),
                float(ph["latitude"]),
                float(ph["longitude"]),
            )
        alt_pharmacies.sort(key=lambda r: r["distance_km"])

        if not alt_pharmacies:
            st.caption("No approved active pharmacies with recorded inventory found nearby.")
        else:
            for ph in alt_pharmacies[:4]:
                demo_b = '<span class="mf-badge mf-badge-demo">DEMO DATA</span>' if ph["is_demo_data"] else ""
                ac1, ac2 = st.columns([3.8, 1.4], vertical_alignment="center")
                with ac1:
                    render_html(
                        f'<div class="mf-med-card">'
                        f'<div class="mf-med-head">'
                        f'<div class="mf-med-title">🏥 {escape(ph["name"])} {demo_b}</div>'
                        f'<div class="mf-med-price">{ph["distance_km"]} km</div></div>'
                        f'<div class="mf-med-meta">'
                        f'<b>Address:</b> {escape(ph["address"])}<br/>'
                        f'<b>Contact:</b> {escape(ph["contact_number"])} &nbsp;|&nbsp; '
                        f'<b>Recorded Medicines:</b> {int(ph["available_skus"])} items ({int(ph["total_units"])} units)'
                        f'</div></div>'
                    )
                with ac2:
                    is_alt_open = st.session_state.get("search_alt_detail_pharm_id") == ph["pharmacy_id"]
                    if st.button(
                        "✖️ Close Details" if is_alt_open else "👁️ View Details",
                        key=f"alt_ph_det_{ph['pharmacy_id']}",
                        type="secondary",
                        width="stretch",
                    ):
                        st.session_state["search_alt_detail_pharm_id"] = None if is_alt_open else ph["pharmacy_id"]
                        st.rerun()

                if st.session_state.get("search_alt_detail_pharm_id") == ph["pharmacy_id"]:
                    osm_url = build_osm_directions_url(user_lat, user_lon, ph["latitude"], ph["longitude"])
                    gmap_url = build_google_maps_url(ph["latitude"], ph["longitude"], ph["name"])
                    render_html(
                        f'<div class="mf-card" style="border-left:4px solid #0E5CD6; margin-top:0.2rem; margin-bottom:0.8rem;">'
                        f'<div style="font-weight:700; color:#0F172A; margin-bottom:0.35rem;">Pharmacy Details &mdash; {escape(ph["name"])}</div>'
                        f'<div style="font-size:0.9rem; color:#334155;">'
                        f'<b>Address:</b> {escape(ph["address"])}<br/>'
                        f'<b>Phone:</b> <a href="tel:{escape(ph["contact_number"])}">{escape(ph["contact_number"])}</a> &nbsp;|&nbsp; '
                        f'<b>Directions:</b> <a href="{escape(osm_url)}" target="_blank">OpenStreetMap</a> &middot; '
                        f'<a href="{escape(gmap_url)}" target="_blank">Google Maps</a>'
                        f'</div></div>'
                    )
                    if st.button("🗺️ View All Nearby Pharmacies", key=f"alt_map_{ph['pharmacy_id']}", type="primary"):
                        st.session_state["cust_nav"] = "Nearby Pharmacies"
                        st.rerun()
        return

    st.success(
        f"Found {len(results)} approved active pharmac{'y' if len(results) == 1 else 'ies'} stocking "
        f"**{results[0]['medicine_name']} — {results[0]['strength']} ({results[0]['dosage_form']})**."
    )

    tab_cards, tab_table = st.tabs(["Pharmacy Medicine Cards", "Comparison Table"])
    with tab_cards:
        for r in results[:16]:
            rx_badge = "Rx Required" if r["requires_prescription"] else "OTC / General"
            rx_cls = "mf-badge-pending" if r["requires_prescription"] else "mf-badge-approved"
            demo_badge = '<span class="mf-badge mf-badge-demo">DEMO DATA</span>' if r["inventory_is_demo"] else ""
            can_reserve = (r["pharmacy_status"] == "Approved") and (int(r["quantity"] or 0) > 0)
            c1, c2 = st.columns([3.5, 1.4], vertical_alignment="center")
            with c1:
                render_html(
                    f'<div class="mf-med-card">'
                    f'<div class="mf-med-head">'
                    f'<div><div class="mf-med-title">{escape(r["medicine_name"])} &mdash; {escape(r["strength"])} ({escape(r["dosage_form"])})</div>'
                    f'<div style="margin-top:0.25rem;">'
                    f'<span class="mf-badge {rx_cls}">{rx_badge}</span>'
                    f'<span class="mf-badge mf-badge-demo">{escape(r["category"])}</span>'
                    f'{demo_badge}</div></div>'
                    f'<div class="mf-med-price">{escape(format_inr(r["price"]))}</div></div>'
                    f'<div class="mf-med-meta">'
                    f'<b>Pharmacy:</b> {escape(r["pharmacy_name"])} &middot; {escape(r["pharmacy_address"])}<br/>'
                    f'<b>Available Quantity:</b> {int(r["quantity"])} units &nbsp;|&nbsp; '
                    f'<b>Distance:</b> {r["distance_km"]} km &nbsp;|&nbsp; '
                    f'<b>Last Stock Update:</b> {escape(format_timestamp_short(r["last_inventory_update"]))}<br/>'
                    f'<b>Contact:</b> {escape(r["contact_number"])} &nbsp;|&nbsp; '
                    f'<small>Kannada: {escape(r["kannada_name"] or "N/A")} &middot; Exp: {escape(r["expiry_date"])}</small>'
                    f'</div></div>'
                )
            with c2:
                is_open = st.session_state.get("search_detail_inv_id") == r["inventory_id"]
                if st.button(
                    "✖️ Close Details" if is_open else "👁️ View Details",
                    key=f"search_details_{r['inventory_id']}",
                    type="secondary",
                    width="stretch",
                ):
                    st.session_state["search_detail_inv_id"] = None if is_open else r["inventory_id"]
                    st.rerun()

                if can_reserve:
                    if st.button("🛒 Reserve Medicine", key=f"search_res_{r['inventory_id']}", type="primary", width="stretch"):
                        st.session_state["reserve_pharmacy_id"] = r["pharmacy_id"]
                        st.session_state["reserve_inventory_id"] = r["inventory_id"]
                        st.session_state["cust_nav"] = "My Reservations"
                        st.rerun()
                else:
                    st.caption("Reservation unavailable")

            if st.session_state.get("search_detail_inv_id") == r["inventory_id"]:
                osm_url = build_osm_directions_url(user_lat, user_lon, r["latitude"], r["longitude"])
                gmap_url = build_google_maps_url(r["latitude"], r["longitude"], r["pharmacy_name"])
                other_stock = fetch_all(
                    """
                    SELECT m.name, m.strength, m.dosage_form, i.quantity, i.price
                    FROM Inventory i
                    INNER JOIN Medicines m ON m.medicine_id = i.medicine_id
                    WHERE i.pharmacy_id = ? AND i.quantity > 0
                    ORDER BY m.name ASC, m.strength ASC
                    LIMIT 6
                    """,
                    (r["pharmacy_id"],),
                )
                other_items_html = ", ".join(
                    f"{escape(om['name'])} {escape(om['strength'])} ({int(om['quantity'])} u &middot; {escape(format_inr(om['price']))})"
                    for om in other_stock
                )
                render_html(
                    f'<div class="mf-card" style="border-left:4px solid #0E5CD6; margin-top:0.15rem; margin-bottom:0.85rem;">'
                    f'<div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:0.45rem;">'
                    f'<div style="font-weight:700; color:#0F172A; font-size:1.02rem;">🏥 {escape(r["pharmacy_name"])} &mdash; Full Details</div>'
                    f'<span class="mf-badge mf-badge-approved">Approved &amp; Active</span></div>'
                    f'<div style="font-size:0.9rem; color:#334155; line-height:1.55;">'
                    f'<b>Address:</b> {escape(r["pharmacy_address"])}<br/>'
                    f'<b>Contact Number:</b> <a href="tel:{escape(r["contact_number"])}">{escape(r["contact_number"])}</a> &nbsp;|&nbsp; '
                    f'<b>Distance:</b> {r["distance_km"]} km<br/>'
                    f'<b>Medicine:</b> {escape(r["medicine_name"])} &mdash; {escape(r["strength"])} ({escape(r["dosage_form"])}) &middot; '
                    f'<b>Manufacturer:</b> {escape(r["manufacturer"])} &middot; '
                    f'<b>Batch:</b> {escape(r["batch_number"])} &middot; '
                    f'<b>Expiry:</b> {escape(r["expiry_date"])}<br/>'
                    f'<b>Price:</b> {escape(format_inr(r["price"]))} &nbsp;|&nbsp; '
                    f'<b>Available Quantity:</b> {int(r["quantity"])} units &nbsp;|&nbsp; '
                    f'<b>Last Stock Update:</b> {escape(format_timestamp_short(r["last_inventory_update"]))}<br/>'
                    f'<b>Other Recorded Medicines Here:</b> {other_items_html or "None"}<br/>'
                    f'<div style="margin-top:0.45rem;">'
                    f'<b>Directions:</b> <a href="{escape(osm_url)}" target="_blank">🗺️ OpenStreetMap Directions</a> &nbsp;&middot;&nbsp; '
                    f'<a href="{escape(gmap_url)}" target="_blank">📍 Google Maps</a>'
                    f'</div></div></div>'
                )
                d_col1, d_col2 = st.columns([1.4, 1.4])
                with d_col1:
                    if st.button("🗺️ View All Nearby Pharmacies Map", key=f"det_map_{r['inventory_id']}", type="secondary", width="stretch"):
                        st.session_state["cust_nav"] = "Nearby Pharmacies"
                        st.rerun()
                with d_col2:
                    if can_reserve and st.button(
                        "🛒 Reserve from This Pharmacy",
                        key=f"det_res_{r['inventory_id']}",
                        type="primary",
                        width="stretch",
                    ):
                        st.session_state["reserve_pharmacy_id"] = r["pharmacy_id"]
                        st.session_state["reserve_inventory_id"] = r["inventory_id"]
                        st.session_state["cust_nav"] = "My Reservations"
                        st.rerun()

    with tab_table:
        summary_df = pd.DataFrame([
            {
                "Medicine": r["medicine_name"],
                "Kannada": r["kannada_name"],
                "Strength": r["strength"],
                "Dosage Form": r["dosage_form"],
                "Pharmacy": r["pharmacy_name"],
                "Available Qty": int(r["quantity"]),
                "Price": format_inr(r["price"]),
                "Distance (km)": r["distance_km"],
                "Last Stock Update": format_timestamp_short(r["last_inventory_update"]),
                "Source": "DEMO DATA" if r["inventory_is_demo"] else "Live DB",
            }
            for r in results
        ])
        st.dataframe(summary_df, width="stretch", hide_index=True)
