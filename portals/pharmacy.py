"""Dedicated Pharmacy Owner Portal (/pharmacy) with separate login, registration, and SaaS console."""

from datetime import date, timedelta

import streamlit as st

from authentication.auth import login_user, refresh_session_user
from authentication.security import check_role_access
from backend.pharmacy_routes import create_owner_jwt
from database.db import fetch_one
from pharmacy.analytics import render_sales_analytics, render_stock_prediction
from pharmacy.dashboard import render_pharmacy_dashboard
from pharmacy.inventory import (
    render_add_medicine,
    render_inventory_management,
    render_low_stock_alerts,
    render_suppliers_and_purchases,
)
from pharmacy.profile import get_owner_pharmacies, render_pharmacy_profile
from pharmacy.reservations import render_owner_reservations
from pharmacy.sales import render_record_sales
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

OWNER_NAV_ITEMS = [
    ("Dashboard", "📊"),
    ("Medicine Management", "💊"),
    ("Inventory Management", "📦"),
    ("Suppliers & Purchases", "🚚"),
    ("Reservations", "📥"),
    ("Record Sales", "🧾"),
    ("AI Stock Prediction", "📈"),
    ("Low Stock Alerts", "⚠️"),
    ("Sales Analytics", "📉"),
    ("Pharmacy Profile", "🏥"),
    ("Logout", "🚪"),
]

session_user = refresh_session_user(st.session_state.get("auth_user"))
st.session_state["auth_user"] = session_user

if session_user is None:
    render_brand_sidebar_header("Pharmacy Partner Portal")
    st.sidebar.page_link("portals/home.py", label="MediFind AI Home", icon="🏥", width="stretch")
    st.sidebar.page_link("portals/customer.py", label="Customer Portal", icon="🛒", width="stretch")
    st.sidebar.page_link("portals/admin.py", label="Admin Portal", icon="🛡️", width="stretch")
    render_sidebar_footer_art()

    render_top_brand_bar("pharmacy")
    render_portal_nav_strip("pharmacy")
    render_soft_hero(
        headline_prefix="Pharmacy Partner Management,",
        headline_accent="Inventory & ML Insights",
        subtitle="Manage medicine stock, import spreadsheets, prevent overselling, and predict shortages with Scikit-learn.",
        tone="pharmacy",
        accent_color="green",
        show_doctor=True,
    )

    col_info, col_auth = st.columns([1.05, 1.35])
    with col_info:
        icon_img = svg_img_tag(PORTAL_SVGS["pharmacy"], 44, 44, "Pharmacy Portal")
        render_html(
            f'<div class="mf-card">'
            f'<div style="display:flex;align-items:center;gap:0.75rem;margin-bottom:0.75rem;">{icon_img}'
            f'<div><h3 style="margin:0;">Built for Independent Pharmacies</h3>'
            f'<small style="color:#0D9488;font-weight:700;">Inventory &bull; Sales &bull; ML Forecasting</small></div></div>'
            f'<ul class="mf-portal-list">'
            f"<li><b>Full Inventory CRUD:</b> Manage batches, strengths, expiry &amp; prices.</li>"
            f"<li><b>Bulk Import:</b> Upload validated CSV or Excel (.xlsx) stock sheets.</li>"
            f"<li><b>Transactional Sales:</b> Automatically reduce stock and prevent overselling.</li>"
            f"<li><b>ML Stock-Out Alerts:</b> Forecast 7&ndash;30 day demand &amp; shortage dates.</li>"
            f"<li><b>Pickup Reservations:</b> Accept, prepare &amp; complete customer orders.</li>"
            f"</ul></div>"
        )
        st.info("**Demo Owner Login (DEMO DATA):** Mobile `9123456780` | Password `Owner@123`")

    with col_auth:
        tab_login, tab_reg = st.tabs(["Pharmacy Owner Sign In", "Register as Pharmacy Owner"])
        with tab_login:
            with st.form("owner_login_form"):
                mob = st.text_input("Owner Mobile Number", placeholder="e.g., 9123456780")
                pw = st.text_input("Password", type="password", placeholder="Enter your password")
                if st.form_submit_button("Sign In to Pharmacy Console", type="primary", width="stretch"):
                    ok, msg, user = login_user(mob, pw, expected_role="pharmacy_owner")
                    if ok:
                        st.session_state["auth_user"] = user
                        st.session_state["pharmacy_jwt"] = create_owner_jwt(user)
                        st.session_state["owner_page"] = "Dashboard"
                        st.rerun()
                    else:
                        st.error(msg)
        with tab_reg:
            render_registration_panel("pharmacy_owner", "Pharmacy Owner")

elif not check_role_access(session_user, ("pharmacy_owner",)):
    render_brand_sidebar_header("Access Restricted", session_user)
    render_top_brand_bar("pharmacy", session_user)
    render_role_restricted_notice(session_user, "the Pharmacy Owner Portal (/pharmacy)")

else:
    render_brand_sidebar_header("Pharmacy Partner SaaS", session_user)
    current = sync_portal_page("owner_nav", "owner_page", "Dashboard")
    # Map legacy route labels seamlessly
    if current == "Add Medicine":
        current = "Medicine Management"
        st.session_state["owner_page"] = current
    elif current == "Stock Prediction":
        current = "AI Stock Prediction"
        st.session_state["owner_page"] = current

    chosen = render_sidebar_pill_menu(OWNER_NAV_ITEMS, current, "owner_sb")
    if chosen != current:
        st.session_state["owner_page"] = chosen
        st.rerun()

    render_sidebar_footer_art("owner_nav", "Low Stock Alerts")
    st.sidebar.page_link("portals/home.py", label="MediFind AI Home", icon="🏥", width="stretch")

    owned_stores = get_owner_pharmacies(session_user["user_id"])
    store_label = owned_stores[0]["name"] if owned_stores else "Setup Pharmacy Profile"
    soon_dt = (date.today() + timedelta(days=30)).strftime("%Y-%m-%d")
    alert_row = fetch_one(
        """
        SELECT
            (SELECT COUNT(*) FROM Reservations r INNER JOIN Pharmacies p ON p.pharmacy_id = r.pharmacy_id WHERE p.owner_id = ? AND r.status = 'Pending')
            + (SELECT COUNT(*) FROM Inventory i INNER JOIN Pharmacies p ON p.pharmacy_id = i.pharmacy_id WHERE p.owner_id = ? AND (i.quantity <= i.min_stock_level OR i.expiry_date <= ?)) AS c
        """,
        (session_user["user_id"], session_user["user_id"], soon_dt),
    ) or {}
    render_user_topbar(f"Pharmacy Portal · {store_label}", "/pharmacy", session_user, alert_count=int(alert_row.get("c", 0)))

    if current == "Logout":
        logout_user()
        st.rerun()
    elif current == "Dashboard":
        render_pharmacy_dashboard(session_user)
    elif current == "Pharmacy Profile":
        render_pharmacy_profile(session_user)
    elif current == "Inventory Management":
        render_inventory_management(session_user)
    elif current == "Medicine Management":
        render_add_medicine(session_user)
    elif current == "Suppliers & Purchases":
        render_suppliers_and_purchases(session_user)
    elif current == "Record Sales":
        render_record_sales(session_user)
    elif current == "AI Stock Prediction":
        render_stock_prediction(session_user)
    elif current == "Low Stock Alerts":
        render_low_stock_alerts(session_user)
    elif current == "Sales Analytics":
        render_sales_analytics(session_user)
    elif current == "Reservations":
        render_owner_reservations(session_user)
