"""Pharmacy Owner profile registration and location management."""

from html import escape
from pathlib import Path
from typing import Any, Optional, Tuple

import streamlit as st

from database.db import fetch_all, fetch_one, transaction
from utils.helpers import format_timestamp_short, log_activity
from utils.maps import BENGALURU_LOCATIONS, DEFAULT_LOCATION
from utils.ui_components import render_html, render_section_header, status_pill_html
from utils.validators import validate_coordinates, validate_mobile, validate_name


def register_or_update_pharmacy(
    owner_id: int,
    owner_name: str,
    name: str,
    address: str,
    city: str,
    contact_number: str,
    latitude: float,
    longitude: float,
    pharmacy_id: Optional[int] = None,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, str, Optional[int]]:
    """Create a Pending pharmacy or update an existing owned pharmacy."""
    ok_name, clean_name = validate_name(name, "Pharmacy name")
    if not ok_name:
        return False, clean_name, None
    if len((address or "").strip()) < 5:
        return False, "Pharmacy address must be at least 5 characters.", None
    ok_mob, clean_contact = validate_mobile(contact_number)
    if not ok_mob:
        # Allow landline format such as 080xxxxxxxx as fallback if digits >= 8
        digits_only = "".join(ch for ch in (contact_number or "") if ch.isdigit())
        if len(digits_only) < 8 or len(digits_only) > 12:
            return False, "Enter a valid 10-digit mobile or 8–12 digit pharmacy telephone number.", None
        clean_contact = digits_only
    ok_coord, coord_msg = validate_coordinates(latitude, longitude)
    if not ok_coord:
        return False, coord_msg, None

    clean_addr = address.strip()
    clean_city = (city or "Bengaluru").strip()

    if pharmacy_id is None:
        with transaction(db_path) as conn:
            cur = conn.execute(
                """
                INSERT INTO Pharmacies (owner_id, name, address, city, contact_number, latitude, longitude, status, is_demo_data)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'Pending', 0)
                """,
                (owner_id, clean_name, clean_addr, clean_city, clean_contact, float(latitude), float(longitude)),
            )
            new_pid = int(cur.lastrowid)

        log_activity(
            actor_id=owner_id,
            actor_role="pharmacy_owner",
            actor_name=owner_name,
            pharmacy_id=new_pid,
            activity_type="Pharmacy Registration",
            description=f"Registered pharmacy '{clean_name}' (Status: Pending Admin Approval).",
            db_path=db_path,
        )
        return True, f"Pharmacy '{clean_name}' registered! Status is Pending until approved by an administrator.", new_pid

    existing = fetch_one(
        "SELECT * FROM Pharmacies WHERE pharmacy_id = ? AND owner_id = ?",
        (pharmacy_id, owner_id),
        db_path=db_path,
    )
    if existing is None:
        return False, "Unauthorized: pharmacy not found under your owner account.", None

    with transaction(db_path) as conn:
        conn.execute(
            """
            UPDATE Pharmacies
            SET name = ?, address = ?, city = ?, contact_number = ?, latitude = ?, longitude = ?,
                updated_at = datetime('now', 'localtime')
            WHERE pharmacy_id = ? AND owner_id = ?
            """,
            (clean_name, clean_addr, clean_city, clean_contact, float(latitude), float(longitude), pharmacy_id, owner_id),
        )
    log_activity(
        actor_id=owner_id,
        actor_role="pharmacy_owner",
        actor_name=owner_name,
        pharmacy_id=pharmacy_id,
        activity_type="Pharmacy Profile Updated",
        description=f"Updated profile details for pharmacy '{clean_name}'.",
        db_path=db_path,
    )
    return True, "Pharmacy profile updated successfully.", pharmacy_id


def get_owner_pharmacies(owner_id: int, db_path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    """Return all pharmacies belonging to the logged-in owner."""
    return fetch_all(
        "SELECT * FROM Pharmacies WHERE owner_id = ? ORDER BY created_at DESC, pharmacy_id DESC",
        (owner_id,),
        db_path=db_path,
    )


def render_pharmacy_selector(owner_id: int) -> Optional[dict[str, Any]]:
    """Render an owner pharmacy selector if they manage more than one pharmacy."""
    pharmacies = get_owner_pharmacies(owner_id)
    if not pharmacies:
        return None
    if len(pharmacies) == 1:
        return pharmacies[0]

    ph_map = {p["pharmacy_id"]: p for p in pharmacies}
    selected_id = st.selectbox(
        "Active Pharmacy Workspace",
        options=list(ph_map.keys()),
        format_func=lambda pid: f"{ph_map[pid]['name']} ({ph_map[pid]['status']})",
        key="owner_active_pharmacy_id",
    )
    return ph_map[selected_id]


def render_pharmacy_profile(user: dict[str, Any]) -> None:
    """Render Pharmacy Profile creation and editing screen."""
    render_section_header("🏥 Pharmacy Profile & Registration", "Manage your store details, map coordinates, and approval status.")
    pharmacies = get_owner_pharmacies(user["user_id"])

    if pharmacies:
        st.markdown("#### Your Registered Pharmacies")
        for ph in pharmacies:
            pill = status_pill_html(ph["status"])
            demo_tag = '<span class="mf-badge mf-badge-demo">DEMO DATA</span>' if ph["is_demo_data"] else ""
            render_html(
                f'<div class="mf-card">'
                f'<b>{escape(ph["name"])}</b> {pill} {demo_tag}<br/>'
                f'<span>{escape(ph["address"])}, {escape(ph["city"])} | Contact: {escape(ph["contact_number"])}</span><br/>'
                f'<small>Coordinates: ({ph["latitude"]:.4f}, {ph["longitude"]:.4f}) &middot; Updated: {escape(format_timestamp_short(ph["updated_at"]))}</small>'
                f'</div>'
            )

        selected_edit = st.selectbox(
            "Select Pharmacy to Edit",
            options=[p["pharmacy_id"] for p in pharmacies],
            format_func=lambda pid: next(p["name"] for p in pharmacies if p["pharmacy_id"] == pid),
        )
        cur_ph = next(p for p in pharmacies if p["pharmacy_id"] == selected_edit)

        with st.form("edit_pharmacy_form"):
            st.markdown("#### Update Pharmacy Details")
            name = st.text_input("Pharmacy Name", value=cur_ph["name"])
            address = st.text_input("Address", value=cur_ph["address"])
            c1, c2 = st.columns(2)
            with c1:
                city = st.text_input("City", value=cur_ph["city"])
                lat = st.number_input("Latitude", value=float(cur_ph["latitude"]), format="%.6f")
            with c2:
                contact = st.text_input("Contact Number", value=cur_ph["contact_number"])
                lon = st.number_input("Longitude", value=float(cur_ph["longitude"]), format="%.6f")

            if st.form_submit_button("Save Profile Changes", type="primary", width="stretch"):
                ok, msg, _ = register_or_update_pharmacy(
                    owner_id=user["user_id"],
                    owner_name=user["full_name"],
                    name=name,
                    address=address,
                    city=city,
                    contact_number=contact,
                    latitude=lat,
                    longitude=lon,
                    pharmacy_id=cur_ph["pharmacy_id"],
                )
                if ok:
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)

    st.divider()
    with st.expander("➕ Register a New Pharmacy (Requires Admin Approval)", expanded=(not pharmacies)):
        preset_area = st.selectbox("Quick Coordinate Preset (Optional)", options=["Custom", *BENGALURU_LOCATIONS.keys()])
        def_lat, def_lon = BENGALURU_LOCATIONS.get(preset_area, DEFAULT_LOCATION)

        with st.form("new_pharmacy_form"):
            n_name = st.text_input("Pharmacy Name", placeholder="e.g., Arogyam Community Pharmacy")
            n_addr = st.text_input("Street Address", placeholder="e.g., 22, MG Road, Indiranagar, Bengaluru")
            c1, c2 = st.columns(2)
            with c1:
                n_city = st.text_input("City", value="Bengaluru")
                n_lat = st.number_input("Latitude", value=float(def_lat), format="%.6f")
            with c2:
                n_contact = st.text_input("Contact Number", placeholder="10-digit mobile or landline")
                n_lon = st.number_input("Longitude", value=float(def_lon), format="%.6f")

            st.info("New pharmacies begin with status **Pending** and appear in customer searches once approved by an Admin.")
            if st.form_submit_button("Register Pharmacy", type="primary", width="stretch"):
                ok, msg, _ = register_or_update_pharmacy(
                    owner_id=user["user_id"],
                    owner_name=user["full_name"],
                    name=n_name,
                    address=n_addr,
                    city=n_city,
                    contact_number=n_contact,
                    latitude=n_lat,
                    longitude=n_lon,
                )
                if ok:
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)
