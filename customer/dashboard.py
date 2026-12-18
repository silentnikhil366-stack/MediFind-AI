"""Customer Home (mockup-matched), AI Health Assistant, and Customer Profile pages."""

from html import escape
from typing import Any

import pandas as pd
import streamlit as st

from aiml.health_assistant import (
    EMERGENCY_WARNING_SIGNS,
    HEALTH_DISCLAIMER,
    INDIA_EMERGENCY_NUMBERS,
    SUPPORTED_SYMPTOMS,
    evaluate_health_guidance,
    get_follow_up_questions,
)
from aiml.medicine_ocr import match_ocr_text_to_medicines, scan_medicine_package
from aiml.smart_search import (
    get_autocomplete_suggestions,
    search_medicines,
    suggest_medicine_spelling,
)
from authentication.auth import change_user_password
from customer.reservations import get_customer_reservations
from database.db import fetch_all, fetch_one, transaction
from database.sample_data import sync_demo_pharmacies_for_location
from utils.config import get_google_maps_api_key, is_google_maps_configured
from utils.helpers import format_inr, format_timestamp_short, log_activity
from utils.live_gps_component import render_gps_locator_widget, render_interactive_map_widget
from utils.maps import (
    BENGALURU_LOCATIONS,
    DEFAULT_LOCATION,
    build_google_directions_url,
    build_google_maps_url,
    build_osm_directions_url,
    clear_user_location_consent,
    combine_nearby_pharmacies,
    compute_distance_details,
    compute_distance_km,
    discover_real_pharmacies_within_radius,
    fetch_route_directions,
    geocode_area_city_or_pin,
    save_user_location_consent,
    search_nearby_pharmacies_db,
)
from utils.ui_components import (
    asset_data_uri,
    render_bottom_demo_notice,
    render_callout,
    render_html,
    render_pastel_kpis,
    render_section_header,
    render_soft_hero,
    status_pill_html,
)


def submit_customer_complaint(
    user_id: int,
    user_name: str,
    pharmacy_id: int | None,
    subject: str,
    description: str,
) -> tuple[bool, str]:
    """Save a customer complaint or support request for administrator review."""
    clean_subj = (subject or "").strip()
    clean_desc = (description or "").strip()
    if len(clean_subj) < 4 or len(clean_desc) < 10:
        return False, "Please provide a clear subject (4+ chars) and description (10+ chars)."

    with transaction() as conn:
        conn.execute(
            """
            INSERT INTO Complaints (user_id, pharmacy_id, subject, description, status, admin_notes, is_demo_data)
            VALUES (?, ?, ?, ?, 'Open', '', 0)
            """,
            (user_id, pharmacy_id, clean_subj, clean_desc),
        )
    log_activity(
        actor_id=user_id,
        actor_role="customer",
        actor_name=user_name,
        pharmacy_id=pharmacy_id,
        activity_type="Complaint Submitted",
        description=f"Customer submitted support ticket: {clean_subj}",
    )
    return True, "Support request submitted to MediFind AI Admin."


HOME_RADIUS_KM = 5.0


def _render_pharmacy_inline_details(
    pharmacy_id: int,
    pharmacy_name: str,
    pharmacy_address: str,
    contact_number: str,
    distance_km: float,
    user_lat: float,
    user_lon: float,
    dest_lat: float,
    dest_lon: float,
    selected_row: dict[str, Any] | None = None,
    key_prefix: str = "home",
    pincode: str = "",
    distance_label: str = "",
) -> None:
    """Render expanded pharmacy contact, Google Maps/OSM directions, and stocked medicines inline."""
    osm_url = build_osm_directions_url(user_lat, user_lon, dest_lat, dest_lon)
    gdir_url = build_google_directions_url(user_lat, user_lon, dest_lat, dest_lon)
    gmap_url = build_google_maps_url(dest_lat, dest_lon, pharmacy_name)
    dist_disp = distance_label or f"{distance_km} km"
    other_stock = fetch_all(
        """
        SELECT i.inventory_id, m.name, m.strength, m.dosage_form, i.quantity, i.price
        FROM Inventory i
        INNER JOIN Medicines m ON m.medicine_id = i.medicine_id
        WHERE i.pharmacy_id = ? AND i.quantity > 0
        ORDER BY m.name ASC, m.strength ASC
        LIMIT 6
        """,
        (pharmacy_id,),
    )
    other_html = ", ".join(
        f"{escape(om['name'])} {escape(om['strength'])} ({int(om['quantity'])} u &middot; {escape(format_inr(om['price']))})"
        for om in other_stock
    )
    sel_html = ""
    if selected_row is not None:
        sel_html = (
            f'<b>Selected Medicine:</b> {escape(selected_row["medicine_name"])} &mdash; {escape(selected_row["strength"])} '
            f'({escape(selected_row["dosage_form"])}) &middot; '
            f'<b>Manufacturer:</b> {escape(selected_row["manufacturer"])} &middot; '
            f'<b>Batch:</b> {escape(selected_row["batch_number"])} &middot; '
            f'<b>Exp:</b> {escape(selected_row["expiry_date"])}<br/>'
        )
    pin_html = f" &middot; <b>PIN:</b> {escape(pincode)}" if pincode else ""
    render_html(
        f'<div class="mf-card" style="border-left:4px solid #0E5CD6; margin-top:0.2rem; margin-bottom:0.8rem;">'
        f'<div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:0.4rem;">'
        f'<div style="font-weight:700; color:#0F172A; font-size:1.0rem;">🏥 {escape(pharmacy_name)} &mdash; Full Details</div>'
        f'<span class="mf-badge mf-badge-approved">Approved &amp; Active</span></div>'
        f'<div style="font-size:0.9rem; color:#334155; line-height:1.55;">'
        f'<b>Address:</b> {escape(pharmacy_address)}{pin_html}<br/>'
        f'<b>Contact:</b> <a href="tel:{escape(contact_number)}">{escape(contact_number)}</a> &nbsp;|&nbsp; '
        f'<b>Distance:</b> {escape(dist_disp)}<br/>'
        f'{sel_html}'
        f'<b>Recorded Medicines Here:</b> {other_html or "None"}<br/>'
        f'<div style="margin-top:0.4rem;">'
        f'<b>Navigation:</b> <a href="{escape(gdir_url)}" target="_blank">🧭 Google Maps Directions</a> &nbsp;&middot;&nbsp; '
        f'<a href="{escape(gmap_url)}" target="_blank">📍 Google Maps Pin</a> &nbsp;&middot;&nbsp; '
        f'<a href="{escape(osm_url)}" target="_blank">🗺️ OpenStreetMap</a>'
        f'</div></div></div>'
    )
    b1, b2 = st.columns([1.2, 1.2])
    with b1:
        st.link_button("🧭 Get Directions", gdir_url, width="stretch")
    if selected_row is None and other_stock:
        with b2:
            if st.button(f"🛒 Reserve Stock at {pharmacy_name}", key=f"{key_prefix}_det_res_{pharmacy_id}", type="primary", width="stretch"):
                st.session_state["reserve_pharmacy_id"] = pharmacy_id
                st.session_state["reserve_inventory_id"] = other_stock[0]["inventory_id"]
                st.session_state["cust_nav"] = "My Reservations"
                st.rerun()


def render_customer_home(user: dict[str, Any]) -> None:
    """Render unified Customer Home with Smart Search (<= 5 km ordered medicals), integrated Upload Scanner, and Overview."""
    render_soft_hero(
        headline_prefix="Your Smart Medicine Finder,",
        headline_accent="Powered by AI",
        subtitle="Search medicines, upload strips to scan with AI, and find approved medicals within 5 km ordered closest first.",
        tone="sky",
        accent_color="green",
        show_doctor=True,
    )

    if "prefill_search_query" in st.session_state:
        prefill_val = st.session_state.pop("prefill_search_query")
        st.session_state["cust_home_quick_search"] = prefill_val
        st.session_state["home_search_triggered"] = bool((prefill_val or "").strip())

    # Live GPS Location & Area/City/PIN Bar
    gps_state = st.session_state.setdefault("home_gps_state", {})
    save_gps_consent = st.checkbox(
        "Allow saving my detected GPS coordinates during this session (requires location permission)",
        value=bool(st.session_state.get("home_save_gps_consent", False)),
        key="home_save_gps_consent",
    )
    gps_evt = render_gps_locator_widget(
        key="cust_home_live_gps",
        lat=gps_state.get("lat"),
        lon=gps_state.get("lon"),
        accuracy=float(gps_state.get("accuracy") or 0.0),
        permission_granted=bool(gps_state.get("permission_granted", False)),
        source=str(gps_state.get("source") or "preset"),
        area_label=str(gps_state.get("area_label") or st.session_state.get("home_loc_choice", "Bengaluru Central")),
        error_message=str(gps_state.get("error_message") or ""),
        auto_watch=bool(gps_state.get("auto_watch", False)),
        auto_fetch_if_granted=True,
        save_consent=save_gps_consent,
    )
    if isinstance(gps_evt, dict) and gps_evt.get("nonce") != st.session_state.get("home_last_gps_nonce"):
        st.session_state["home_last_gps_nonce"] = gps_evt.get("nonce")
        act = str(gps_evt.get("action") or "")
        if act in ("detect", "refresh", "auto_gps", "watch") and gps_evt.get("lat") is not None:
            new_lat = round(float(gps_evt["lat"]), 6)
            new_lon = round(float(gps_evt["lon"]), 6)
            new_acc = float(gps_evt.get("accuracy") or 0.0)
            st.session_state["home_gps_state"] = {
                "permission_granted": True,
                "lat": new_lat,
                "lon": new_lon,
                "accuracy": new_acc,
                "source": "gps",
                "area_label": "Live GPS Location",
                "error_message": "",
                "auto_watch": bool(gps_state.get("auto_watch", False)),
            }
            st.session_state["home_loc_choice"] = "Live GPS (Detected)"
            st.session_state.pop("home_searched_area", None)
            st.session_state.pop("home_active_route", None)
            if save_gps_consent:
                save_user_location_consent(
                    user_id=int(user["user_id"]),
                    permission_granted=True,
                    latitude=new_lat,
                    longitude=new_lon,
                    accuracy_meters=new_acc,
                    source="gps",
                    area_label="Live GPS Location",
                )
            st.rerun()
        elif act == "clear":
            st.session_state["home_gps_state"] = {}
            st.session_state["home_loc_choice"] = "Bengaluru Central (Cubbon Park / MG Road)"
            st.session_state.pop("home_active_route", None)
            clear_user_location_consent(int(user["user_id"]))
            st.rerun()
        elif act == "toggle_watch":
            gps_state["auto_watch"] = bool(gps_evt.get("auto_watch", False))
        elif "error" in act or act == "unsupported":
            gps_state["permission_granted"] = bool(gps_evt.get("permission_granted", False))
            gps_state["error_message"] = str(gps_evt.get("error_message") or "GPS location unavailable.")
            if gps_evt.get("error_code") == 1:
                clear_user_location_consent(int(user["user_id"]))

    if gps_state.get("error_message") and not gps_state.get("permission_granted"):
        st.warning(f"📍 {gps_state['error_message']}")

    with st.container(border=True):
        pin_c1, pin_c2, pin_c3 = st.columns([3.0, 1.15, 0.85], vertical_alignment="center")
        with pin_c1:
            area_pin_q = st.text_input(
                "Find Pharmacies by Area, City or PIN Code",
                placeholder="Enter Area, City or 6-digit PIN (e.g., 560038, Indiranagar, Jayanagar, Whitefield)...",
                label_visibility="collapsed",
                key="home_area_pin_input",
            )
        with pin_c2:
            if st.button("📍 Find Area / PIN", key="home_area_pin_btn", type="secondary", width="stretch"):
                ok_geo, msg_geo, loc_geo = geocode_area_city_or_pin(area_pin_q)
                if ok_geo and loc_geo is not None:
                    st.session_state["home_searched_area"] = loc_geo
                    st.session_state["home_loc_choice"] = "Searched Area / PIN"
                    st.session_state.pop("home_active_route", None)
                    st.session_state["home_area_pin_feedback"] = ("success", msg_geo)
                    st.rerun()
                else:
                    st.session_state["home_area_pin_feedback"] = ("error", msg_geo)
        with pin_c3:
            if st.button("↺ Reset", key="home_area_pin_reset", type="secondary", width="stretch"):
                st.session_state.pop("home_searched_area", None)
                st.session_state.pop("home_area_pin_feedback", None)
                st.session_state.pop("home_active_route", None)
                if st.session_state.get("home_gps_state", {}).get("permission_granted"):
                    st.session_state["home_loc_choice"] = "Live GPS (Detected)"
                else:
                    st.session_state["home_loc_choice"] = "Bengaluru Central (Cubbon Park / MG Road)"
                st.rerun()

        fb = st.session_state.get("home_area_pin_feedback")
        if fb:
            if fb[0] == "success":
                st.success(fb[1])
            else:
                st.warning(fb[1])

    # Unified Search + Beside-Search Upload Medicine Scanner Bar
    search_col, scan_col = st.columns([3.15, 1.85], vertical_alignment="top")

    with search_col:
        with st.container(border=True):
            render_html('<div style="font-size:1.05rem;font-weight:800;color:#0B2545;margin-bottom:0.35rem;">🔍 Smart Medicine Search (Within 5 km Ordered Results)</div>')
            s_col1, s_col2 = st.columns([4.1, 1.35], vertical_alignment="center")
            with s_col1:
                quick_q = st.text_input(
                    "Search Medicine",
                    placeholder="Search medicine (e.g. Paracetmol, Paracetamol 650, Dolo 500, ಪ್ಯಾರಸಿಟಮಾಲ್)...",
                    label_visibility="collapsed",
                    key="cust_home_quick_search",
                )
            with s_col2:
                search_clicked = st.button("🔍  Search", type="primary", width="stretch", key="cust_home_search_btn")

            loc_choices: list[str] = []
            if gps_state.get("permission_granted") and gps_state.get("lat") is not None:
                loc_choices.append("Live GPS (Detected)")
            if st.session_state.get("home_searched_area"):
                loc_choices.append("Searched Area / PIN")
            loc_choices.extend(["Bengaluru Central (Cubbon Park / MG Road)", *BENGALURU_LOCATIONS.keys(), "Custom Coordinates"])

            if st.session_state.get("home_loc_choice") not in loc_choices:
                st.session_state["home_loc_choice"] = loc_choices[0]

            loc_c, str_c, form_c = st.columns([1.8, 1.0, 1.0])
            with loc_c:
                chosen_loc = st.selectbox("Your Location (5 km radius)", options=loc_choices, key="home_loc_choice")
            strengths = ["All"] + [r["strength"] for r in fetch_all("SELECT DISTINCT strength FROM Medicines ORDER BY strength")]
            forms = ["All"] + [r["dosage_form"] for r in fetch_all("SELECT DISTINCT dosage_form FROM Medicines ORDER BY dosage_form")]
            with str_c:
                strength_filter = st.selectbox("Strength", options=strengths, key="home_strength_filter")
            with form_c:
                form_filter = st.selectbox("Dosage Form", options=forms, key="home_form_filter")

            active_loc_source = "preset"
            active_loc_label = chosen_loc
            searched_area = st.session_state.get("home_searched_area")

            if chosen_loc == "Live GPS (Detected)" and gps_state.get("permission_granted") and gps_state.get("lat") is not None:
                user_lat = float(gps_state["lat"])
                user_lon = float(gps_state["lon"])
                active_loc_source = "gps"
                active_loc_label = "Live GPS Location"
            elif chosen_loc == "Searched Area / PIN" and searched_area:
                user_lat = float(searched_area["latitude"])
                user_lon = float(searched_area["longitude"])
                active_loc_source = "area_pin"
                active_loc_label = str(searched_area.get("label") or "Searched Area")
            elif chosen_loc == "Custom Coordinates":
                cc1, cc2 = st.columns(2)
                with cc1:
                    user_lat = st.number_input("Latitude", value=DEFAULT_LOCATION[0], format="%.6f", key="home_custom_lat")
                with cc2:
                    user_lon = st.number_input("Longitude", value=DEFAULT_LOCATION[1], format="%.6f", key="home_custom_lon")
                active_loc_source = "custom"
                active_loc_label = "Custom Coordinates"
            elif chosen_loc == "Bengaluru Central (Cubbon Park / MG Road)":
                user_lat, user_lon = DEFAULT_LOCATION
                active_loc_source = "demo_preset"
            else:
                user_lat, user_lon = BENGALURU_LOCATIONS[chosen_loc]
                active_loc_source = "demo_preset"

            if active_loc_source == "demo_preset":
                anchor_key = f"{chosen_loc}::{round(float(user_lat), 4)}::{round(float(user_lon), 4)}"
                if st.session_state.get("last_demo_anchor_key") != anchor_key:
                    sync_demo_pharmacies_for_location(float(user_lat), float(user_lon), chosen_loc)
                    st.session_state["last_demo_anchor_key"] = anchor_key
                st.caption(
                    f"📍 4 Core Approved `[DEMO]` pharmacy shops are placed strictly within **5 km** around **{chosen_loc.split('(')[0].strip()}**."
                )
            else:
                st.caption(
                    f"📍 Active Origin: **{active_loc_label}** ({float(user_lat):.5f}, {float(user_lon):.5f}) — using real stored pharmacy coordinates without moving shops."
                )

            clean_q = (quick_q or "").strip()
            suggested_name, suggested_score = suggest_medicine_spelling(clean_q) if clean_q else (None, 0.0)
            if suggested_name:
                st.info(
                    f"Spelling suggestion: showing fuzzy matches for **{suggested_name}** "
                    f"(RapidFuzz score: {suggested_score}%)."
                )

            candidate_meds: list[dict[str, Any]] = []
            if clean_q:
                raw_sugs = get_autocomplete_suggestions(clean_q, limit=12)
                if suggested_name:
                    raw_sugs = get_autocomplete_suggestions(suggested_name, limit=12) + raw_sugs
                seen_ids: set[int] = set()
                strong = [item for item in raw_sugs if float(item.get("match_score", 0.0)) >= 60.0]
                for item in (strong if strong else raw_sugs):
                    mid = int(item["medicine_id"])
                    if mid not in seen_ids:
                        seen_ids.add(mid)
                        candidate_meds.append(item)
                q_tokens = {tok for tok in clean_q.lower().split() if len(tok) >= 2}

                def _home_rank(item: dict[str, Any]) -> tuple[int, int, float]:
                    sug_hit = 1 if (suggested_name and item["name"].lower() == suggested_name.lower()) else 0
                    str_lower = item["strength"].lower()
                    tok_hit = 1 if any(t in str_lower for t in q_tokens if any(ch.isdigit() for ch in t)) else 0
                    return (sug_hit, tok_hit, float(item.get("match_score", 0.0)))

                candidate_meds.sort(key=_home_rank, reverse=True)
            else:
                candidate_meds = fetch_all(
                    """
                    SELECT medicine_id, name, kannada_name, aliases, strength, dosage_form, category, requires_prescription, 100.0 AS match_score
                    FROM Medicines
                    ORDER BY name ASC, strength ASC, dosage_form ASC
                    """
                )

            if strength_filter != "All":
                candidate_meds = [m for m in candidate_meds if m["strength"] == strength_filter]
            if form_filter != "All":
                candidate_meds = [m for m in candidate_meds if m["dosage_form"] == form_filter]

            selected_med: dict[str, Any] | None = None
            selected_med_id: int | None = None
            if candidate_meds:
                option_map: dict[str, dict[str, Any]] = {}
                option_labels: list[str] = []
                forced_mid = st.session_state.pop("home_selected_med_id", None)
                forced_label: str | None = None
                for m in candidate_meds:
                    label = f"{m['name']} — {m['strength']} ({m['dosage_form']})"
                    if label not in option_map:
                        option_map[label] = m
                        option_labels.append(label)
                        if forced_mid is not None and int(m["medicine_id"]) == int(forced_mid):
                            forced_label = label

                query_changed = st.session_state.get("last_home_query_for_sel") != clean_q.lower()
                st.session_state["last_home_query_for_sel"] = clean_q.lower()
                if forced_label and forced_label in option_map:
                    st.session_state["home_selected_med_label"] = forced_label
                elif query_changed or st.session_state.get("home_selected_med_label") not in option_map:
                    st.session_state["home_selected_med_label"] = option_labels[0]

                selected_label = st.selectbox(
                    "Select Exact Medicine (Strength & Dosage Form kept separate)",
                    options=option_labels,
                    key="home_selected_med_label",
                )
                selected_med = option_map[selected_label]
                selected_med_id = int(selected_med["medicine_id"])
            else:
                st.selectbox(
                    "Select Exact Medicine (Strength & Dosage Form kept separate)",
                    options=["No matching catalog medicine found"],
                    disabled=True,
                    key="home_selected_med_empty",
                )

            if search_clicked:
                st.session_state["home_search_triggered"] = True
                st.session_state["home_search_detail_inv_id"] = None

    with scan_col:
        with st.container(border=True):
            render_html(
                '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:0.35rem;">'
                '<div style="font-size:1.02rem;font-weight:800;color:#0B2545;">📷 Upload Medicine Scanner</div>'
                '<span class="mf-badge mf-badge-approved">EasyOCR</span>'
                '</div>'
            )
            home_uploaded = st.file_uploader(
                "Upload strip or box photo",
                type=["png", "jpg", "jpeg", "webp"],
                key="home_scan_file_uploader",
                label_visibility="collapsed",
            )
            if home_uploaded is not None:
                img_bytes = home_uploaded.getvalue()
                st.image(img_bytes, caption="Uploaded Strip / Package", width="stretch")
                if st.button("✨ Scan & Match Medicine", key="home_run_scan_btn", type="primary", width="stretch"):
                    with st.spinner("Extracting printed package text with Pillow + EasyOCR..."):
                        st.session_state["home_last_ocr_result"] = scan_medicine_package(img_bytes, filename=home_uploaded.name)
                ocr_res = st.session_state.get("home_last_ocr_result")
                if ocr_res:
                    if ocr_res.get("extracted_lines"):
                        st.caption("Extracted: " + " | ".join(ocr_res["extracted_lines"][:2]))
                    matches = ocr_res.get("matches") or []
                    if matches:
                        ocr_map = {f"{m['name']} — {m['strength']} ({m['dosage_form']})": m for m in matches}
                        chosen_ocr = st.selectbox("Identified Match", options=list(ocr_map.keys()), key="home_ocr_match_sel")
                        picked = ocr_map[chosen_ocr]
                        if st.button("🔍 Search Within 5 km →", key="home_ocr_search_btn", type="primary", width="stretch"):
                            st.session_state["prefill_search_query"] = f"{picked['name']} {picked['strength']}"
                            st.session_state["home_selected_med_id"] = int(picked["medicine_id"])
                            st.session_state["home_search_triggered"] = True
                            st.rerun()
                    else:
                        st.warning("No confident catalog match found. Try the full scanner or type manually.")
            else:
                st.caption("Upload a clear medicine strip or carton photo beside Search to match printed text (never identifies loose tablets alone).")

            if st.button("🔗 Open Full Medicine Scanner →", key="home_open_full_scanner_btn", type="secondary", width="stretch"):
                st.session_state["cust_nav"] = "Medicine Scanner"
                st.rerun()

    # Active Search Results Section: Nearest Medicals Within 5 km in Distance Order
    search_active = bool(clean_q) or bool(st.session_state.get("home_search_triggered"))
    if search_active:
        c_head, c_clr = st.columns([4.5, 1.0], vertical_alignment="center")
        with c_head:
            render_section_header(
                f"📍 Nearest Medicals Within {int(HOME_RADIUS_KM)} km Radius (Ordered Closest First)",
                "Only approved, active pharmacies with recorded stock are shown. Availability may change—confirm before travelling.",
            )
        with c_clr:
            if st.button("✖ Clear Search", key="home_clear_search_btn", type="secondary", width="stretch"):
                st.session_state["home_search_triggered"] = False
                st.session_state["home_search_detail_inv_id"] = None
                st.session_state["prefill_search_query"] = ""
                st.rerun()

        # Log explicit search queries once per unique query/selection signature
        log_q = clean_q or (selected_med["name"] if selected_med else "")
        log_sig = f"{clean_q.lower()}::{selected_med_id}::{chosen_loc}"
        if log_q and st.session_state.get("last_home_logged_sig") != log_sig:
            st.session_state["last_home_logged_sig"] = log_sig
            search_medicines(
                query=log_q,
                user_lat=user_lat,
                user_lon=user_lon,
                strength_filter=selected_med["strength"] if selected_med else strength_filter,
                dosage_form_filter=selected_med["dosage_form"] if selected_med else form_filter,
                user_id=user["user_id"],
                log_search=True,
            )

        all_matching_rows: list[dict[str, Any]] = []
        if selected_med_id is not None:
            raw_rows = fetch_all(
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
                    p.city AS pharmacy_city,
                    p.pincode AS pharmacy_pincode,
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
            for row in raw_rows:
                dinfo = compute_distance_details(float(user_lat), float(user_lon), float(row["latitude"]), float(row["longitude"]))
                row.update(dinfo)
                row["google_directions_url"] = build_google_directions_url(
                    float(user_lat), float(user_lon), float(row["latitude"]), float(row["longitude"])
                )
                all_matching_rows.append(row)

        within_5km = sorted(
            [r for r in all_matching_rows if float(r["distance_km"]) <= HOME_RADIUS_KM],
            key=lambda r: (int(r["distance_meters"]), float(r["price"])),
        )
        beyond_5km = sorted(
            [r for r in all_matching_rows if float(r["distance_km"]) > HOME_RADIUS_KM],
            key=lambda r: (int(r["distance_meters"]), float(r["price"])),
        )

        st.info("ℹ️ Medicine availability may change. Please confirm stock with the pharmacy before travelling.")

        if within_5km:
            med_title = f"{within_5km[0]['medicine_name']} — {within_5km[0]['strength']} ({within_5km[0]['dosage_form']})"
            st.success(
                f"Found **{len(within_5km)}** approved active medical(s) within **{int(HOME_RADIUS_KM)} km** stocking **{med_title}** (ordered nearest first)."
            )

            tab_list, tab_map_tbl = st.tabs(["Ordered Nearest Medicals (≤ 5 km)", "5 km Interactive Map & Comparison"])
            with tab_list:
                for rank, r in enumerate(within_5km, start=1):
                    rx_badge = "Rx Required" if r["requires_prescription"] else "OTC / General"
                    rx_cls = "mf-badge-pending" if r["requires_prescription"] else "mf-badge-approved"
                    demo_badge = '<span class="mf-badge mf-badge-demo">DEMO DATA</span>' if r["inventory_is_demo"] else ""
                    rank_label = f"#{rank} Nearest" if rank == 1 else f"#{rank}"
                    can_reserve = (r["pharmacy_status"] == "Approved") and (int(r["quantity"] or 0) > 0)
                    pin_txt = f" · PIN: {escape(r.get('pharmacy_pincode') or '')}" if r.get("pharmacy_pincode") else ""

                    mc1, mc2 = st.columns([3.3, 1.7], vertical_alignment="center")
                    with mc1:
                        render_html(
                            f'<div class="mf-med-card">'
                            f'<div class="mf-med-head">'
                            f'<div><div class="mf-med-title">'
                            f'<span class="mf-badge mf-badge-approved">{rank_label} &middot; {escape(r["distance_label"])}</span> '
                            f'{escape(r["pharmacy_name"])}</div>'
                            f'<div style="margin-top:0.25rem;">'
                            f'<b>{escape(r["medicine_name"])} &mdash; {escape(r["strength"])} ({escape(r["dosage_form"])})</b> &nbsp;'
                            f'<span class="mf-badge {rx_cls}">{rx_badge}</span> {demo_badge}'
                            f'</div></div>'
                            f'<div class="mf-med-price">{escape(format_inr(r["price"]))}</div></div>'
                            f'<div class="mf-med-meta">'
                            f'<b>Address:</b> {escape(r["pharmacy_address"])}{pin_txt}<br/>'
                            f'<b>Available Quantity:</b> {int(r["quantity"])} units &nbsp;|&nbsp; '
                            f'<b>Distance:</b> {escape(r["distance_label"])} &nbsp;|&nbsp; '
                            f'<b>Last Stock Update:</b> {escape(format_timestamp_short(r["last_inventory_update"]))}<br/>'
                            f'<b>Contact:</b> <a href="tel:{escape(r["contact_number"])}">{escape(r["contact_number"])}</a> &nbsp;|&nbsp; '
                            f'<small>Kannada: {escape(r["kannada_name"] or "N/A")} &middot; Exp: {escape(r["expiry_date"])}</small>'
                            f'</div></div>'
                        )
                    with mc2:
                        st.link_button("🧭 Get Directions", r["google_directions_url"], width="stretch")
                        if st.button("🛣️ Show Route", key=f"home_srch_rte_{r['inventory_id']}", type="secondary", width="stretch"):
                            rte = fetch_route_directions(float(user_lat), float(user_lon), float(r["latitude"]), float(r["longitude"]))
                            rte["pharmacy_id"] = int(r["pharmacy_id"])
                            rte["pharmacy_name"] = r["pharmacy_name"]
                            rte["dest_lat"] = float(r["latitude"])
                            rte["dest_lon"] = float(r["longitude"])
                            st.session_state["home_active_route"] = rte
                            st.rerun()

                        is_open = st.session_state.get("home_search_detail_inv_id") == r["inventory_id"]
                        if st.button(
                            "✖️ Close Details" if is_open else "👁️ View Details",
                            key=f"home_srch_det_{r['inventory_id']}",
                            type="secondary",
                            width="stretch",
                        ):
                            st.session_state["home_search_detail_inv_id"] = None if is_open else r["inventory_id"]
                            st.rerun()

                        if can_reserve and st.button(
                            "🛒 Reserve Medicine",
                            key=f"home_srch_res_{r['inventory_id']}",
                            type="primary",
                            width="stretch",
                        ):
                            st.session_state["reserve_pharmacy_id"] = r["pharmacy_id"]
                            st.session_state["reserve_inventory_id"] = r["inventory_id"]
                            st.session_state["cust_nav"] = "My Reservations"
                            st.rerun()

                    if st.session_state.get("home_search_detail_inv_id") == r["inventory_id"]:
                        _render_pharmacy_inline_details(
                            pharmacy_id=int(r["pharmacy_id"]),
                            pharmacy_name=r["pharmacy_name"],
                            pharmacy_address=r["pharmacy_address"],
                            contact_number=r["contact_number"],
                            distance_km=float(r["distance_km"]),
                            distance_label=str(r["distance_label"]),
                            pincode=str(r.get("pharmacy_pincode") or ""),
                            user_lat=float(user_lat),
                            user_lon=float(user_lon),
                            dest_lat=float(r["latitude"]),
                            dest_lon=float(r["longitude"]),
                            selected_row=r,
                            key_prefix="home_srch",
                        )

            with tab_map_tbl:
                map_items = [
                    {
                        "pharmacy_id": int(r["pharmacy_id"]),
                        "name": f"#{idx} {r['pharmacy_name']}",
                        "address": r["pharmacy_address"],
                        "pincode": r.get("pharmacy_pincode", ""),
                        "contact_number": r["contact_number"],
                        "latitude": r["latitude"],
                        "longitude": r["longitude"],
                        "distance_km": r["distance_km"],
                        "distance_label": r["distance_label"],
                        "google_directions_url": r["google_directions_url"],
                    }
                    for idx, r in enumerate(within_5km, start=1)
                ]
                render_interactive_map_widget(
                    key="home_search_gmap",
                    api_key=get_google_maps_api_key(),
                    center_lat=float(user_lat),
                    center_lon=float(user_lon),
                    pharmacies=map_items,
                    accuracy_meters=float(gps_state.get("accuracy") or 0.0),
                    user_label=active_loc_label,
                    route=st.session_state.get("home_active_route"),
                    height=330,
                )
                comp_df = pd.DataFrame(
                    [
                        {
                            "Order": f"#{idx}",
                            "Pharmacy": r["pharmacy_name"],
                            "Distance": r["distance_label"],
                            "PIN": r.get("pharmacy_pincode", ""),
                            "Medicine": r["medicine_name"],
                            "Strength": r["strength"],
                            "Form": r["dosage_form"],
                            "Available Qty": int(r["quantity"]),
                            "Price": format_inr(r["price"]),
                            "Last Stock Update": format_timestamp_short(r["last_inventory_update"]),
                            "Contact": r["contact_number"],
                        }
                        for idx, r in enumerate(within_5km, start=1)
                    ]
                )
                st.dataframe(comp_df, width="stretch", hide_index=True)

            if False:
                pass
        else:
            target_desc = (
                f"{selected_med['name']} — {selected_med['strength']} ({selected_med['dosage_form']})"
                if selected_med is not None
                else (clean_q or "your search")
            )
            st.warning(f"No matching availability found within {int(HOME_RADIUS_KM)} km for **{target_desc}**.")
            st.info(
                "MediFind AI never recommends automatic medicine substitutions. Consult a doctor or pharmacist before switching medicines. "
                "You can try another catalog search stocked within 5 km or browse nearby medicals below."
            )

            # Nearby 5 km catalog alternatives (actual items in stock within 5 km)
            nearby_catalog = fetch_all(
                """
                SELECT DISTINCT m.medicine_id, m.name, m.strength, m.dosage_form, p.latitude, p.longitude
                FROM Inventory i
                INNER JOIN Medicines m ON m.medicine_id = i.medicine_id
                INNER JOIN Pharmacies p ON p.pharmacy_id = i.pharmacy_id
                INNER JOIN Users u ON u.user_id = p.owner_id
                WHERE p.status = 'Approved' AND u.is_active = 1 AND i.quantity > 0
                """
            )
            avail_5km_meds: list[dict[str, Any]] = []
            seen_alt_ids: set[int] = set()
            for item in nearby_catalog:
                if compute_distance_km(user_lat, user_lon, item["latitude"], item["longitude"]) <= HOME_RADIUS_KM:
                    mid = int(item["medicine_id"])
                    if mid not in seen_alt_ids:
                        seen_alt_ids.add(mid)
                        avail_5km_meds.append(item)
            if avail_5km_meds:
                st.markdown("**Available Within 5 km (Click to Search):**")
                acols = st.columns(min(len(avail_5km_meds), 3))
                for idx, am in enumerate(avail_5km_meds[:6]):
                    with acols[idx % 3]:
                        if st.button(f"🔎 {am['name']} ({am['strength']})", key=f"home_alt_chip_{idx}", type="secondary", width="stretch"):
                            st.session_state["prefill_search_query"] = f"{am['name']} {am['strength']}"
                            st.session_state["home_selected_med_id"] = int(am["medicine_id"])
                            st.rerun()
    else:
        pass

    # Real database metrics & strictly within-5-km pharmacies (plus live GPS discovery when GPS/Area/PIN active)
    stats = fetch_one(
        """
        SELECT
            (SELECT COUNT(*) FROM Pharmacies p INNER JOIN Users u ON u.user_id = p.owner_id WHERE p.status = 'Approved' AND u.is_active = 1) AS active_pharmacies,
            (SELECT COALESCE(SUM(i.quantity), 0) FROM Inventory i INNER JOIN Pharmacies p ON p.pharmacy_id = i.pharmacy_id INNER JOIN Users u ON u.user_id = p.owner_id WHERE p.status = 'Approved' AND u.is_active = 1) AS total_units
        """
    ) or {}

    auto_discover_live = active_loc_source in ("gps", "area_pin", "custom")
    db_within_5km = search_nearby_pharmacies_db(
        user_lat=float(user_lat),
        user_lon=float(user_lon),
        radius_km=HOME_RADIUS_KM,
        only_with_stock=True,
        sort_by="nearest",
    )

    # Lower 2-Column Split: Left = Interactive Map & Strictly Within-5-km Pharmacies | Right = Quick Access + Health Tip
    # Precompute filters first so KPI & map stay 100% in sync cleanly
    rad_choices = ["1 km", "2 km", "5 km"]
    if st.session_state.get("home_nearby_radius_filter") not in rad_choices:
        st.session_state["home_nearby_radius_filter"] = "5 km"

    rad_opt_pre = st.session_state.get("home_nearby_radius_filter", "5 km")
    radius_val_pre = {"1 km": 1.0, "2 km": 2.0, "5 km": 5.0}.get(rad_opt_pre, HOME_RADIUS_KM)

    disc_result: dict[str, Any] = {"pharmacies": [], "source": "", "warning": ""}
    if auto_discover_live or st.session_state.get("home_discover_live_nearby", False):
        disc_result = discover_real_pharmacies_within_radius(
            user_lat=float(user_lat),
            user_lon=float(user_lon),
            radius_km=radius_val_pre,
        )

    kpi_combined = combine_nearby_pharmacies(
        db_pharmacies=db_within_5km,
        discovered_pharmacies=disc_result.get("pharmacies", []) if radius_val_pre == HOME_RADIUS_KM else [
            p for p in disc_result.get("pharmacies", []) if float(p.get("distance_km", 0.0)) <= HOME_RADIUS_KM
        ],
        radius_km=HOME_RADIUS_KM,
        sort_by="nearest",
    )
    nearest_label = kpi_combined[0]["distance_label"] if kpi_combined else f"None ≤ {int(HOME_RADIUS_KM)} km"

    # 4 Pastel Stat Cards
    render_pastel_kpis(
        [
            {"label": "Medicines Available", "value": f"{int(stats.get('total_units', 0)):,} units", "icon": "💊", "tone": "blue"},
            {"label": "Within 5 km Medicals", "value": f"{len(kpi_combined)} nearby", "icon": "🏪", "tone": "green"},
            {"label": "Nearest Pharmacy", "value": nearest_label, "icon": "📍", "tone": "purple"},
            {"label": "Health Support", "value": "24×7", "icon": "🛡️", "tone": "orange"},
        ]
    )

    col_left, col_right = st.columns([1.22, 1.0])

    with col_left:
        with st.container(border=True):
            render_html('<div style="font-size:1.05rem;font-weight:800;color:#0B2545;margin-bottom:0.2rem;">🗺️ Google Maps &amp; Nearby Pharmacies (Strictly ≤ 5 km)</div>')

            flt1, flt2, flt3 = st.columns([1.0, 1.1, 1.1])
            with flt1:
                rad_opt = st.selectbox(
                    "Distance Filter (Max 5 km)",
                    options=rad_choices,
                    index=2,
                    key="home_nearby_radius_filter",
                )
            with flt2:
                txt_filter = st.text_input("Filter Area / PIN / Name", placeholder="Optional area or PIN...", key="home_nearby_text_filter")
            with flt3:
                sort_opt = st.selectbox(
                    "Sort Order",
                    options=["Nearest Distance", "Most Stock", "Pharmacy Name"],
                    key="home_nearby_sort_filter",
                )

            radius_val = {"1 km": 1.0, "2 km": 2.0, "5 km": 5.0}.get(rad_opt, HOME_RADIUS_KM)
            sort_key = {"Nearest Distance": "nearest", "Most Stock": "stock", "Pharmacy Name": "name"}[sort_opt]

            if not auto_discover_live:
                discover_toggle = st.checkbox(
                    "Also detect real Google Places / OpenStreetMap pharmacies within 5 km",
                    value=bool(st.session_state.get("home_discover_live_nearby", False)),
                    key="home_discover_live_nearby",
                )
            else:
                discover_toggle = True

            db_filtered = search_nearby_pharmacies_db(
                user_lat=float(user_lat),
                user_lon=float(user_lon),
                radius_km=radius_val,
                area_or_pin=txt_filter,
                only_with_stock=True,
                sort_by=sort_key,
            )

            ext_items: list[dict[str, Any]] = []
            if discover_toggle:
                if abs(radius_val - radius_val_pre) > 0.01 or not disc_result.get("source"):
                    disc_result = discover_real_pharmacies_within_radius(
                        user_lat=float(user_lat),
                        user_lon=float(user_lon),
                        radius_km=radius_val,
                        area_or_pin=txt_filter,
                    )
                clean_f = (txt_filter or "").strip().lower()
                ext_items = [
                    it for it in disc_result.get("pharmacies", [])
                    if float(it.get("distance_km", 0.0)) <= radius_val
                    and (not clean_f or clean_f in f"{it.get('name', '')} {it.get('address', '')} {it.get('pincode', '')}".lower())
                ]

            display_list = combine_nearby_pharmacies(
                db_pharmacies=db_filtered,
                discovered_pharmacies=ext_items,
                radius_km=radius_val,
                sort_by=sort_key,
            )

            if discover_toggle and disc_result.get("source") and disc_result.get("source") != "Unavailable":
                st.caption(f"🛰️ Live Discovery Source: **{disc_result['source']}** — detected within **{rad_opt}** of your active location.")
            if discover_toggle and disc_result.get("warning"):
                st.warning(disc_result["warning"])

            active_route = st.session_state.get("home_active_route")
            if active_route:
                with st.container(border=True):
                    r_col1, r_col2 = st.columns([2.6, 1.1], vertical_alignment="center")
                    with r_col1:
                        dur_part = f" ({active_route['duration_text']})" if active_route.get("duration_text") else ""
                        st.markdown(
                            f"**🛣️ Active Route → {active_route.get('pharmacy_name', 'Selected Pharmacy')}**: "
                            f"{active_route.get('distance_text', '')}{dur_part} · _{active_route.get('source', '')}_"
                        )
                        if active_route.get("warning"):
                            st.caption(active_route["warning"])
                    with r_col2:
                        if active_route.get("google_maps_url"):
                            st.link_button("🧭 Open Turn-by-Turn", active_route["google_maps_url"], width="stretch")
                        if st.button("✖ Clear Route", key="home_clear_route_btn", width="stretch"):
                            st.session_state.pop("home_active_route", None)
                            st.rerun()
                    if active_route.get("steps"):
                        with st.expander("Turn-by-Turn Directions Summary", expanded=False):
                            for step_idx, step_txt in enumerate(active_route["steps"], start=1):
                                st.write(f"{step_idx}. {step_txt}")

            render_interactive_map_widget(
                key="home_overview_gmap",
                api_key=get_google_maps_api_key(),
                center_lat=float(user_lat),
                center_lon=float(user_lon),
                pharmacies=display_list,
                accuracy_meters=float(gps_state.get("accuracy") or 0.0),
                user_label=active_loc_label,
                route=active_route,
                height=265,
            )
            if not is_google_maps_configured():
                st.caption("ℹ️ Add `GOOGLE_MAPS_API_KEY` in `.env` for Google Maps JS API, Places & DirectionsService; live OpenStreetMap discovery & Google Maps navigation links are active.")

            if display_list:
                with st.container(height=360, border=False):
                    for idx, ph in enumerate(display_list, start=1):
                        is_partner = bool(ph.get("is_registered_partner", True))
                        demo_tag = '<span class="mf-badge mf-badge-demo">Demo</span>' if ph.get("is_demo_data") else ""
                        if is_partner:
                            status_badge = '<span class="mf-badge mf-badge-approved">Approved &amp; Active</span>'
                            meta_line = f"{int(ph.get('sku_count') or 0)} medicine(s) in stock"
                        else:
                            status_badge = f'<span class="mf-badge mf-badge-demo">{escape(str(ph.get("source") or "Discovered Nearby"))}</span>'
                            meta_line = escape(str(ph.get("opening_hours") or "Live mapped pharmacy (verify stock by phone/visit)"))

                        pin_part = f" &middot; PIN: {escape(ph.get('pincode') or '')}" if ph.get("pincode") else ""
                        render_html(
                            f'<div class="mf-nearest-card" style="margin-bottom:0.4rem;">'
                            f'<div class="mf-nearest-title">#{idx} 🏥 {escape(ph["name"])} {demo_tag}</div>'
                            f'<div class="mf-nearest-meta"><b>{escape(ph["distance_label"])}</b> &middot; '
                            f'{status_badge} &middot; {meta_line}{pin_part}<br/>'
                            f'<span>{escape(ph["address"])}</span> &middot; '
                            f'<a href="tel:{escape(ph["contact_number"])}">{escape(ph["contact_number"])}</a></div>'
                            f"</div>"
                        )
                        if is_partner:
                            ab1, ab2, ab3 = st.columns(3)
                        else:
                            ab1, ab2 = st.columns(2)
                        with ab1:
                            st.link_button("🧭 Get Directions", ph["google_directions_url"], width="stretch")
                        with ab2:
                            if st.button("🛣️ Show Route", key=f"home_ov_rte_{ph['pharmacy_id']}", type="secondary", width="stretch"):
                                rte = fetch_route_directions(float(user_lat), float(user_lon), float(ph["latitude"]), float(ph["longitude"]))
                                rte["pharmacy_id"] = int(ph["pharmacy_id"])
                                rte["pharmacy_name"] = ph["name"]
                                rte["dest_lat"] = float(ph["latitude"])
                                rte["dest_lon"] = float(ph["longitude"])
                                st.session_state["home_active_route"] = rte
                                st.rerun()
                        if is_partner:
                            with ab3:
                                ov_open = st.session_state.get("home_ov_detail_ph_id") == ph["pharmacy_id"]
                                if st.button(
                                    "✖ Close" if ov_open else "👁️ Details",
                                    key=f"home_ov_det_{ph['pharmacy_id']}",
                                    type="secondary",
                                    width="stretch",
                                ):
                                    st.session_state["home_ov_detail_ph_id"] = None if ov_open else ph["pharmacy_id"]
                                    st.rerun()

                            if st.session_state.get("home_ov_detail_ph_id") == ph["pharmacy_id"]:
                                _render_pharmacy_inline_details(
                                    pharmacy_id=int(ph["pharmacy_id"]),
                                    pharmacy_name=ph["name"],
                                    pharmacy_address=ph["address"],
                                    contact_number=ph["contact_number"],
                                    distance_km=float(ph["distance_km"]),
                                    distance_label=str(ph["distance_label"]),
                                    pincode=str(ph.get("pincode") or ""),
                                    user_lat=float(user_lat),
                                    user_lon=float(user_lon),
                                    dest_lat=float(ph["latitude"]),
                                    dest_lon=float(ph["longitude"]),
                                    selected_row=None,
                                    key_prefix="home_ov",
                                )
            else:
                st.info(f"No pharmacies found strictly within **{rad_opt}** of **{active_loc_label}**. Try increasing the filter to 5 km or searching another area/PIN.")

    with col_right:
        with st.container(border=True):
            render_html('<div style="font-size:1.05rem;font-weight:800;color:#0B2545;margin-bottom:0.2rem;">⚡ Quick Access</div>')
            render_html('<div class="mf-qa-wrap"></div>')
            qa1, qa2, qa3, qa4 = st.columns(4)
            with qa1:
                if st.button("🔍\nSample\nSearch", key="qa_search_med", type="secondary", width="stretch"):
                    st.session_state["prefill_search_query"] = "Paracetamol"
                    st.rerun()
            with qa2:
                if st.button("📷\nScan\nMedicine", key="qa_scan_med", type="secondary", width="stretch"):
                    st.session_state["cust_nav"] = "Medicine Scanner"
                    st.rerun()
            with qa3:
                if st.button("💚\nHealth\nAssistant", key="qa_health_ai", type="secondary", width="stretch"):
                    st.session_state["cust_nav"] = "AI Health Assistant"
                    st.rerun()
            with qa4:
                if st.button("📅\nMy\nReservations", key="qa_my_res", type="secondary", width="stretch"):
                    st.session_state["cust_nav"] = "My Reservations"
                    st.rerun()

        with st.container(border=True):
            tip_uri = asset_data_uri("health_tip_glass.webp")
            tip_img = f'<img src="{tip_uri}" width="84" height="84" alt="Hydration" style="border-radius:12px;flex-shrink:0;" />' if tip_uri else ""
            render_html(
                f'<div class="mf-health-tip-card">'
                f'<div><div class="mf-health-tip-title">💡 Health Tip</div>'
                f'<p class="mf-health-tip-text">Stay hydrated, get enough rest, and consult a doctor if symptoms persist.</p></div>'
                f"{tip_img}</div>"
            )
            if st.button("Learn More →", key="home_health_tip_btn", type="secondary", width="content"):
                st.session_state["cust_nav"] = "AI Health Assistant"
                st.rerun()

    # Bottom Full-Width Mint Notice Strip
    render_bottom_demo_notice(
        text="Note: Availability should be confirmed with the pharmacy before visiting.",
        badge="Demo Data",
    )


def render_ai_health_assistant(user: dict[str, Any]) -> None:
    """Render the rule-based Customer AI Health Assistant module."""
    render_section_header(
        "🩺 AI Health Assistant (Safety-First Triage)",
        "Deterministic rule-based guidance supporting Fever, Cough, Cold, Sneezing, Headache, and Sore throat.",
    )
    render_callout(HEALTH_DISCLAIMER, kind="warning", title="Medical Disclaimer")

    with st.expander("🚨 India Emergency Helplines (Always Available)", expanded=False):
        for line in INDIA_EMERGENCY_NUMBERS:
            st.markdown(f"- **{line}**")

    render_html('<div class="mf-card"><h4 style="margin:0;">Step 1: Emergency Warning Check</h4></div>')
    warning_signs = st.multiselect(
        "Are any of these urgent / emergency warning signs present right now?",
        options=EMERGENCY_WARNING_SIGNS,
    )

    col1, col2 = st.columns(2)
    with col1:
        temperature_band = st.selectbox(
            "Measured Temperature (if known)",
            options=[
                "Normal / Not Measured",
                "Mild (99°F – 100.4°F / 37.2°C – 38°C)",
                "Moderate (100.5°F – 101.9°F / 38.1°C – 38.8°C)",
                "High (102°F – 103.9°F / 38.9°C – 39.9°C)",
                "Very High (>= 104°F / 40°C)",
            ],
        )
    with col2:
        age_group = st.selectbox(
            "Age Group",
            options=[
                "Teen / Adult (12–59 yrs)",
                "Infant / Child (< 12 yrs)",
                "Older Adult (60+ yrs)",
            ],
        )

    if warning_signs or temperature_band == "Very High (>= 104°F / 40°C)":
        immediate_res = evaluate_health_guidance(
            symptoms=[],
            duration="< 24 hours",
            temperature_band=temperature_band,
            severity="Severe",
            age_group=age_group,
            warning_signs=warning_signs,
        )
        points_html = "".join(f"<li>{escape(pt)}</li>" for pt in immediate_res["guidance_points"])
        render_html(
            f'<div class="mf-emergency">'
            f'<h3>🚨 {escape(immediate_res["outcome"])}: {escape(immediate_res["headline"])}</h3>'
            f'<p><b>Detected triggers:</b> {escape("; ".join(immediate_res["reasons"]))}</p>'
            f"<ul>{points_html}</ul>"
            f'<p><b>India Emergency Numbers:</b> 112 (National Emergency) | 108 (Ambulance)</p>'
            f"</div>"
        )
        st.caption(immediate_res["disclaimer"])
        return

    render_html('<div class="mf-card"><h4 style="margin:0;">Step 2: Symptoms &amp; Context</h4></div>')
    symptoms = st.multiselect("Select current symptoms", options=SUPPORTED_SYMPTOMS)
    c_a, c_b = st.columns(2)
    with c_a:
        duration = st.selectbox("Duration of symptoms", options=["< 24 hours", "1-2 days", "3-5 days", "> 5 days"])
    with c_b:
        severity = st.selectbox("Symptom Severity", options=["Mild", "Moderate", "Severe"])

    allergies_or_meds = st.text_input(
        "Allergies, chronic conditions, pregnancy, or current medications (optional)",
        placeholder="e.g., Penicillin allergy, asthma, diabetes, or none",
    )

    follow_up_answers: dict[str, str] = {}
    follow_ups = get_follow_up_questions(symptoms)
    if follow_ups:
        render_html('<div class="mf-card"><h4 style="margin:0;">Step 3: Follow-Up Safety Questions</h4></div>')
        for fq in follow_ups:
            follow_up_answers[fq["key"]] = st.radio(fq["prompt"], options=fq["options"], key=f"ha_{fq['key']}")

    if st.button("Get Safe Health Guidance", type="primary", width="stretch"):
        result = evaluate_health_guidance(
            symptoms=symptoms,
            duration=duration,
            temperature_band=temperature_band,
            severity=severity,
            age_group=age_group,
            warning_signs=warning_signs,
            allergies_or_meds=allergies_or_meds,
            follow_up_answers=follow_up_answers,
        )

        outcome = result["outcome"]
        if outcome == "Emergency Assistance":
            st.error(f"🚨 **{outcome} — {result['headline']}**")
        elif outcome == "Seek Urgent Medical Attention":
            st.warning(f"⚠️ **{outcome} — {result['headline']}**")
        elif outcome == "Contact a Doctor":
            st.info(f"👨‍⚕️ **{outcome} — {result['headline']}**")
        else:
            st.success(f"💚 **{outcome} — {result['headline']}**")

        st.markdown("**Assessment Factors:**")
        for r in result["reasons"]:
            st.write(f"- {r}")

        st.markdown("**Recommended Next Steps (Non-Diagnostic):**")
        for pt in result["guidance_points"]:
            st.write(f"- {pt}")

        if result["show_contact_doctor"]:
            with st.expander("📞 Contact Doctor / Medical Support Options", expanded=(outcome in ("Contact a Doctor", "Seek Urgent Medical Attention"))):
                st.write("- **Tele-MANAS / National Health Helplines & eSanjeevani OPD:** Seek registered physician teleconsultation through government or local clinic channels.")
                st.write("- **Emergency Numbers (India):** `112` (National Emergency Response) · `108` (Ambulance Service).")
                st.write("- **Safety Reminder:** MediFind AI does not diagnose diseases, prescribe medicines, or recommend antibiotic or OTC dosages.")

        render_callout(result["disclaimer"], kind="warning", title="Medical Disclaimer")


def render_customer_profile(user: dict[str, Any]) -> None:
    """Render Customer Profile, Reservation History, Account Settings, and Support Tickets."""
    render_section_header("👤 Customer Profile & Settings", "Manage your account credentials, review reservations, or reach platform support.")

    col1, col2 = st.columns([1.15, 1.85])
    with col1:
        status_html = status_pill_html("Active" if user.get("is_active") else "Inactive")
        render_html(
            f'<div class="mf-card">'
            f"<h4>Account Summary</h4>"
            f'<p><b>Full Name:</b> {escape(str(user["full_name"]))}</p>'
            f'<p><b>Mobile Number:</b> {escape(str(user["mobile"]))}</p>'
            f"<p><b>Portal Role:</b> Customer</p>"
            f"<p><b>Status:</b> {status_html}</p>"
            f'<p style="margin:0;"><b>Registered:</b> {escape(format_timestamp_short(user.get("created_at")))}</p>'
            f"</div>"
        )

        with st.form("cust_pw_form"):
            st.markdown("#### Update Password")
            cur_pw = st.text_input("Current Password", type="password")
            new_pw = st.text_input("New Password", type="password")
            conf_pw = st.text_input("Confirm New Password", type="password")
            if st.form_submit_button("Update Password", type="primary", width="stretch"):
                ok, msg = change_user_password(user["user_id"], cur_pw, new_pw, conf_pw)
                if ok:
                    st.success(msg)
                else:
                    st.error(msg)

    with col2:
        st.markdown("#### Recent Reservation History")
        res_rows = get_customer_reservations(user["user_id"])
        if not res_rows:
            st.info("You have not made any reservations yet.")
        else:
            df = pd.DataFrame([
                {
                    "ID": f"#{r['reservation_id']}",
                    "Medicine": f"{r['medicine_name']} ({r['strength']})",
                    "Pharmacy": r["pharmacy_name"],
                    "Qty": r["quantity"],
                    "Total": format_inr(r["total_amount"]),
                    "Status": r["status"],
                    "Date": format_timestamp_short(r["created_at"]),
                }
                for r in res_rows[:10]
            ])
            st.dataframe(df, width="stretch", hide_index=True)

        st.markdown("#### Complaints & Support")
        pharmacies = fetch_all("SELECT pharmacy_id, name FROM Pharmacies WHERE status = 'Approved' ORDER BY name")
        ph_opts = {0: "General Platform Issue"}
        for p in pharmacies:
            ph_opts[p["pharmacy_id"]] = p["name"]

        with st.form("cust_complaint_form"):
            selected_ph = st.selectbox("Related Pharmacy (Optional)", options=list(ph_opts.keys()), format_func=lambda k: ph_opts[k])
            subj = st.text_input("Subject", placeholder="e.g., Incorrect stock count or pickup delay")
            desc = st.text_area("Details", placeholder="Describe the issue clearly for the admin support team...")
            if st.form_submit_button("Submit Support Ticket", type="primary", width="stretch"):
                ok, msg = submit_customer_complaint(
                    user_id=user["user_id"],
                    user_name=user["full_name"],
                    pharmacy_id=selected_ph if selected_ph != 0 else None,
                    subject=subj,
                    description=desc,
                )
                if ok:
                    st.success(msg)
                else:
                    st.error(msg)
