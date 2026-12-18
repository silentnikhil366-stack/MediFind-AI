"""Shared authentication panels, RBAC guards, and portal navigation helpers."""

from typing import Any

import streamlit as st

from authentication.api_client import api_request
from authentication.security import generate_demo_otp
from utils.ui_components import render_callout

PORTAL_PAGE_MAP = {
    "home": ("portals/home.py", "Home (/)", "🏥"),
    "customer": ("portals/customer.py", "Customer (/customer)", "🛒"),
    "pharmacy": ("portals/pharmacy.py", "Pharmacy (/pharmacy)", "💊"),
    "admin": ("portals/admin.py", "Admin (/admin)", "🛡️"),
}


def logout_user() -> None:
    """Clear active user session state cleanly."""
    session_keys = {
        "auth_user",
        "customer_jwt",
        "admin_jwt",
        "pharmacy_jwt",
        "customer_auth_view",
        "owner_auth_view",
        "admin_auth_view",
        "adm_otp_challenge",
        "adm_otp_verified",
        "adm_reset_challenge",
        "adm_reset_verified",
        "adm_reg_email_ch",
        "adm_reg_email_verified",
        "adm_reg_phone_ch",
        "adm_reg_phone_verified",
        "cust_page",
        "owner_page",
        "admin_page",
        "cust_nav",
        "owner_nav",
        "admin_nav",
        "cust_radio",
        "owner_radio",
        "admin_radio",
        "last_ocr_result",
        "prefill_search_query",
    }
    for key in session_keys:
        st.session_state.pop(key, None)


def sync_portal_page(pending_key: str, active_key: str, default_page: str) -> str:
    """Safely transfer cross-page button redirects for pill-button sidebar menus."""
    if pending_key in st.session_state:
        st.session_state[active_key] = st.session_state.pop(pending_key)
    if active_key not in st.session_state:
        st.session_state[active_key] = default_page
    return st.session_state[active_key]


def sync_sidebar_nav(pending_key: str, active_key: str, radio_key: str, default_page: str) -> str:
    """Safely transfer cross-page button redirects before rendering st.sidebar.radio."""
    if pending_key in st.session_state:
        target = st.session_state.pop(pending_key)
        st.session_state[active_key] = target
        st.session_state[radio_key] = target
    if active_key not in st.session_state:
        st.session_state[active_key] = default_page
    return st.session_state[active_key]


def render_portal_nav_strip(current_portal: str) -> None:
    """Render clean clickable portal route links (/, /customer, /pharmacy, /admin)."""
    cols = st.columns(4)
    for col, (key, (path, label, icon)) in zip(cols, PORTAL_PAGE_MAP.items()):
        with col:
            st.page_link(
                path,
                label=label,
                icon=icon,
                disabled=(key == current_portal),
                width="stretch",
            )


def render_role_restricted_notice(user: dict[str, Any], required_portal_label: str) -> None:
    """Block unauthorized cross-portal access cleanly and link back to the user's portal."""
    user_role = user.get("role", "")
    role_to_portal = {
        "customer": ("portals/customer.py", "Go to Customer Portal", "🛒"),
        "pharmacy_owner": ("portals/pharmacy.py", "Go to Pharmacy Portal", "💊"),
        "admin": ("portals/admin.py", "Go to Admin Portal", "🛡️"),
    }
    target_path, btn_label, icon = role_to_portal.get(
        user_role, ("portals/home.py", "Return to Home", "🏥")
    )

    render_callout(
        f"Access restricted: your current session is signed in as '{user_role.replace('_', ' ').title()}', "
        f"which is not permitted to view {required_portal_label}.",
        kind="danger",
        title="Role-Based Access Control",
    )
    c1, c2, c3 = st.columns(3)
    with c1:
        st.page_link(target_path, label=btn_label, icon=icon, width="stretch")
    with c2:
        st.page_link("portals/home.py", label="MediFind AI Home", icon="🏥", width="stretch")
    with c3:
        if st.button("Sign Out to Switch", type="primary", width="stretch"):
            logout_user()
            st.rerun()


def render_registration_panel(role: str, label: str) -> None:
    """Render Customer or Pharmacy Owner registration with clearly labelled DEMO OTP."""
    otp_state_key = f"demo_otp_{role}"
    verified_state_key = f"demo_otp_verified_{role}"
    verified_mobile_key = f"demo_otp_mobile_{role}"

    st.markdown(f"#### Create Your {label} Account")
    render_callout(
        "Local Development DEMO OTP: verification code is displayed on-screen for testing. No actual SMS is sent.",
        kind="info",
        title="DEMO OTP Notice",
    )

    c1, c2 = st.columns([2.2, 1.2], vertical_alignment="bottom")
    with c1:
        reg_mobile = st.text_input(
            "Mobile Number (10 digits)",
            key=f"reg_mob_{role}",
            placeholder="e.g., 9876501234",
        )
    with c2:
        if st.button("Generate DEMO OTP", key=f"gen_otp_{role}", width="stretch"):
            st.session_state[otp_state_key] = generate_demo_otp()
            st.session_state[verified_state_key] = False
            st.session_state[verified_mobile_key] = ""

    if st.session_state.get(otp_state_key):
        st.warning(f"**DEMO OTP (Local Testing Only):** `{st.session_state[otp_state_key]}`")
        o1, o2 = st.columns([2.2, 1.2], vertical_alignment="bottom")
        with o1:
            entered_otp = st.text_input(
                "Enter 6-Digit DEMO OTP",
                key=f"ent_otp_{role}",
                placeholder="Enter the 6-digit code shown above",
            )
        with o2:
            if st.button("Verify OTP", key=f"ver_otp_{role}", width="stretch"):
                if entered_otp.strip() == st.session_state[otp_state_key]:
                    st.session_state[verified_state_key] = True
                    st.session_state[verified_mobile_key] = reg_mobile.strip()
                    st.success("DEMO OTP verified! Complete the form below.")
                else:
                    st.session_state[verified_state_key] = False
                    st.session_state[verified_mobile_key] = ""
                    st.error("DEMO OTP does not match.")

    with st.form(f"register_form_{role}"):
        full_name = st.text_input(
            "Full Name" if role == "customer" else "Pharmacy Owner Full Name",
            key=f"reg_name_{role}",
            placeholder="Enter your full legal name",
        )
        pw = st.text_input("Create Password (min 6 characters)", type="password", key=f"reg_pw_{role}")
        confirm_pw = st.text_input("Confirm Password", type="password", key=f"reg_cpw_{role}")
        submit_reg = st.form_submit_button(
            f"Create {label} Account",
            type="primary",
            width="stretch",
        )

    if submit_reg:
        is_verified_for_mobile = bool(
            st.session_state.get(verified_state_key)
            and st.session_state.get(verified_mobile_key) == reg_mobile.strip()
        )
        code, res = api_request(
            "POST",
            "/api/auth/register",
            payload={
                "full_name": full_name,
                "mobile": reg_mobile,
                "password": pw,
                "confirm_password": confirm_pw,
                "role": role,
                "otp_verified": is_verified_for_mobile,
            },
        )
        if code in (200, 201):
            st.session_state.pop(otp_state_key, None)
            st.session_state.pop(verified_state_key, None)
            st.session_state.pop(verified_mobile_key, None)
            st.success(res.get("message", "Account created successfully! Please log in."))
        else:
            st.error(res.get("message", "Registration failed."))
