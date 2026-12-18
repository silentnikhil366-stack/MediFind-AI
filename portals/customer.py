"""Dedicated Customer Portal (/customer) with separate login, registration, and mockup-matched workspace."""

import streamlit as st

from authentication.api_client import api_request
from authentication.auth import refresh_session_user
from authentication.security import check_role_access
from customer.dashboard import render_ai_health_assistant, render_customer_home, render_customer_profile
from customer.reservations import render_customer_reservations
from customer.scanner import render_medicine_scanner
from database.db import fetch_one
from portals.shared import (
    logout_user,
    render_portal_nav_strip,
    render_registration_panel,
    render_role_restricted_notice,
    sync_portal_page,
)
from utils.ui_components import (
    PORTAL_SVGS,
    render_brand_sidebar_header,
    render_html,
    render_sidebar_footer_art,
    render_sidebar_pill_menu,
    render_soft_hero,
    render_top_brand_bar,
    render_user_topbar,
    svg_img_tag,
)

CUSTOMER_NAV_ITEMS = [
    ("Home", "🏠"),
    ("Medicine Scanner", "📷"),
    ("AI Health Assistant", "💙"),
    ("My Reservations", "📅"),
    ("Profile", "👤"),
    ("Logout", "🚪"),
]

session_user = refresh_session_user(st.session_state.get("auth_user"))
st.session_state["auth_user"] = session_user

if session_user is None:
    render_brand_sidebar_header("Customer Portal")
    st.sidebar.page_link("portals/home.py", label="MediFind AI Home", icon="🏥", width="stretch")
    st.sidebar.page_link("portals/pharmacy.py", label="Pharmacy Portal", icon="💊", width="stretch")
    st.sidebar.page_link("portals/admin.py", label="Admin Portal", icon="🛡️", width="stretch")
    render_sidebar_footer_art()

    render_top_brand_bar("customer")
    render_portal_nav_strip("customer")
    render_soft_hero(
        headline_prefix="Customer Healthcare Portal,",
        headline_accent="Find • Check • Care",
        subtitle="Find approved nearby pharmacies, compare medicine prices, scan strips with OCR, and reserve pickups.",
        tone="sky",
        accent_color="green",
        show_doctor=True,
    )

    col_info, col_auth = st.columns([1.05, 1.35])
    with col_info:
        icon_img = svg_img_tag(PORTAL_SVGS["customer"], 44, 44, "Customer Portal")
        render_html(
            f'<div class="mf-card">'
            f'<div style="display:flex;align-items:center;gap:0.75rem;margin-bottom:0.75rem;">{icon_img}'
            f'<div><h3 style="margin:0;">Patient &amp; Caregiver Tools</h3>'
            f'<small style="color:#0E9F6E;font-weight:700;">Find &bull; Check &bull; Care</small></div></div>'
            f'<ul class="mf-portal-list">'
            f"<li><b>Smart Search:</b> English &amp; Kannada with RapidFuzz typo correction.</li>"
            f"<li><b>Live GPS &amp; Google Maps:</b> Detect GPS location, Area/PIN search &amp; directions.</li>"
            f"<li><b>Package Scanner:</b> EasyOCR printed label extraction &amp; confirmation.</li>"
            f"<li><b>AI Health Assistant:</b> Safety-first symptom guidance &amp; 112/108 alerts.</li>"
            f"<li><b>Reservations:</b> Reserve medicines and track pickup status live.</li>"
            f"</ul></div>"
        )
        st.info("**Demo Customer Login (DEMO DATA):** Mobile `9876543210` | Password `Customer@123`")

    with col_auth:
        if "customer_auth_view" not in st.session_state:
            st.session_state["customer_auth_view"] = "login"
        auth_view = st.session_state["customer_auth_view"]

        if auth_view == "login":
            with st.container(border=True):
                render_html('<div style="font-weight:800;font-size:1.08rem;color:#0B2545;margin-bottom:0.35rem;">🛒 Customer Sign In</div>')
                with st.form("cust_login_form"):
                    mob = st.text_input("Registered Mobile Number", placeholder="e.g., 9876543210")
                    pw = st.text_input("Password", type="password", placeholder="Enter your password")
                    if st.form_submit_button("Sign In to Customer Portal", type="primary", width="stretch"):
                        code, res = api_request(
                            "POST",
                            "/api/auth/login",
                            payload={"mobile": mob, "password": pw, "role": "customer"},
                        )
                        if code == 200 and res.get("user"):
                            st.session_state["auth_user"] = res["user"]
                            st.session_state["customer_jwt"] = res.get("token", "")
                            st.session_state["cust_page"] = "Home"
                            st.rerun()
                        else:
                            st.error(res.get("message", "Invalid mobile number or password."))

                st.divider()
                nav_l, nav_r = st.columns([1.8, 1.5], vertical_alignment="center")
                with nav_l:
                    st.caption("Don't have an account?")
                with nav_r:
                    if st.button("Register as Customer →", key="cust_goto_register_btn", type="secondary", width="stretch"):
                        st.session_state["customer_auth_view"] = "register"
                        st.rerun()
        else:
            with st.container(border=True):
                render_registration_panel("customer", "Customer")
                st.divider()
                nv1, nv2 = st.columns([2.2, 1.5], vertical_alignment="center")
                with nv1:
                    st.caption("Already have an account?")
                with nv2:
                    if st.button("← Sign In", key="cust_reg_to_login_btn", type="secondary", width="stretch"):
                        st.session_state["customer_auth_view"] = "login"
                        st.rerun()

elif not check_role_access(session_user, ("customer",)):
    render_brand_sidebar_header("Access Restricted", session_user)
    render_top_brand_bar("customer", session_user)
    render_role_restricted_notice(session_user, "the Customer Portal (/customer)")

else:
    render_brand_sidebar_header("Customer Workspace", session_user)
    current = sync_portal_page("cust_nav", "cust_page", "Home")
    if current in ("Medicine Search", "Nearby Pharmacies"):
        current = "Home"
        st.session_state["cust_page"] = "Home"
    chosen = render_sidebar_pill_menu(CUSTOMER_NAV_ITEMS, current, "cust_sb")
    if chosen != current:
        st.session_state["cust_page"] = chosen
        st.rerun()

    st.sidebar.markdown("<div style='height:0.35rem;'></div>", unsafe_allow_html=True)
    render_sidebar_footer_art("cust_nav", "Profile")
    st.sidebar.page_link("portals/home.py", label="MediFind AI Home", icon="🏥", width="stretch")

    alert_row = fetch_one(
        "SELECT COUNT(*) AS c FROM Reservations WHERE customer_id = ? AND status IN ('Pending', 'Accepted', 'Ready for Pickup')",
        (session_user["user_id"],),
    ) or {}
    render_user_topbar("Customer Portal", "/customer", session_user, alert_count=int(alert_row.get("c", 0)))

    if current == "Logout":
        logout_user()
        st.rerun()
    elif current == "Home":
        render_customer_home(session_user)
    elif current == "Medicine Scanner":
        render_medicine_scanner(session_user)
    elif current == "AI Health Assistant":
        render_ai_health_assistant(session_user)
    elif current == "My Reservations":
        render_customer_reservations(session_user)
    elif current == "Profile":
        render_customer_profile(session_user)
