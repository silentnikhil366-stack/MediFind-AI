"""Main MediFind AI Landing Page (/) with three separate portal entry points."""

import streamlit as st

from authentication.auth import refresh_session_user
from database.db import fetch_one
from portals.shared import render_portal_nav_strip
from utils.ui_components import (
    PORTAL_SVGS,
    render_bottom_demo_notice,
    render_brand_sidebar_header,
    render_html,
    render_pastel_kpis,
    render_section_header,
    render_soft_hero,
    render_sidebar_footer_art,
    render_top_brand_bar,
    svg_img_tag,
)

session_user = refresh_session_user(st.session_state.get("auth_user"))
st.session_state["auth_user"] = session_user

render_brand_sidebar_header("Healthcare Marketplace", session_user)
st.sidebar.page_link("portals/customer.py", label="Customer Portal", icon="🛒", width="stretch")
st.sidebar.page_link("portals/pharmacy.py", label="Pharmacy Owner Portal", icon="💊", width="stretch")
st.sidebar.page_link("portals/admin.py", label="Admin Portal", icon="🛡️", width="stretch")
render_sidebar_footer_art()

render_top_brand_bar("home", session_user)
render_portal_nav_strip("home")

render_soft_hero(
    headline_prefix="Your Smart Medicine Finder,",
    headline_accent="Powered by AI",
    subtitle="Find medicines nearby, predict pharmacy shortages with Scikit-learn, scan medicine strips, and access safe health guidance.",
    tone="sky",
    accent_color="green",
    show_doctor=True,
)

pulse = fetch_one(
    """
    SELECT
        (SELECT COUNT(*) FROM Pharmacies p INNER JOIN Users u ON u.user_id = p.owner_id WHERE p.status = 'Approved' AND u.is_active = 1) AS approved_pharmacies,
        (SELECT COUNT(*) FROM Medicines) AS distinct_medicines,
        (SELECT COALESCE(SUM(quantity), 0) FROM Inventory) AS total_units,
        (SELECT COUNT(*) FROM Reservations) AS total_reservations
    """
) or {}

render_pastel_kpis(
    [
        {"label": "Verified Pharmacies", "value": f"{pulse.get('approved_pharmacies', 0)} active", "icon": "🏪", "tone": "green"},
        {"label": "Distinct Medicines", "value": f"{pulse.get('distinct_medicines', 0)} SKUs", "icon": "💊", "tone": "blue"},
        {"label": "Recorded Stock Units", "value": f"{pulse.get('total_units', 0):,}", "icon": "📦", "tone": "purple"},
        {"label": "Platform Reservations", "value": pulse.get("total_reservations", 0), "icon": "🛡️", "tone": "orange"},
    ]
)

render_section_header(
    "Choose Your MediFind AI Portal",
    "Each user role operates in an independent, role-protected workspace with dedicated authentication.",
)

c1, c2, c3 = st.columns(3)

with c1:
    cust_icon = svg_img_tag(PORTAL_SVGS["customer"], 44, 44, "Customer Portal")
    render_html(
        f'<div class="mf-portal-card">'
        f'<div class="mf-portal-card-head">{cust_icon}'
        f'<div><div class="mf-portal-title">Customer Portal</div>'
        f'<div class="mf-portal-route">/customer</div></div></div>'
        f'<p class="mf-portal-desc">Designed like a modern patient care app for medicine discovery, safe guidance, and pickup reservations.</p>'
        f'<ul class="mf-portal-list">'
        f'<li>English &amp; Kannada fuzzy medicine search</li>'
        f'<li>Live GPS, Google Maps locator &amp; directions</li>'
        f'<li>Medicine package OCR scanner (EasyOCR)</li>'
        f'<li>Rule-based safe AI Health Assistant</li>'
        f'<li>Reserve medicines with pickup tracking</li>'
        f'</ul></div>',
        container=c1,
    )
    st.page_link("portals/customer.py", label="Open Customer Portal →", icon="🛒", width="stretch")

with c2:
    pharm_icon = svg_img_tag(PORTAL_SVGS["pharmacy"], 44, 44, "Pharmacy Owner Portal")
    render_html(
        f'<div class="mf-portal-card">'
        f'<div class="mf-portal-card-head">{pharm_icon}'
        f'<div><div class="mf-portal-title">Pharmacy Owner Portal</div>'
        f'<div class="mf-portal-route">/pharmacy</div></div></div>'
        f'<p class="mf-portal-desc">A pharmacy management SaaS console for stock operations, sales tracking, and shortage prevention.</p>'
        f'<ul class="mf-portal-list">'
        f'<li>Medicine inventory CRUD &amp; CSV/Excel import</li>'
        f'<li>Atomic counter sales preventing overselling</li>'
        f'<li>Low-stock &amp; near-expiry alert monitoring</li>'
        f'<li>Scikit-learn ML stock-out demand forecasts</li>'
        f'<li>Accept, prepare &amp; complete reservations</li>'
        f'</ul></div>',
        container=c2,
    )
    st.page_link("portals/pharmacy.py", label="Open Pharmacy Portal →", icon="💊", width="stretch")

with c3:
    adm_icon = svg_img_tag(PORTAL_SVGS["admin"], 44, 44, "Admin Control Portal")
    render_html(
        f'<div class="mf-portal-card">'
        f'<div class="mf-portal-card-head">{adm_icon}'
        f'<div><div class="mf-portal-title">Admin Control Portal</div>'
        f'<div class="mf-portal-route">/admin</div></div></div>'
        f'<p class="mf-portal-desc">Central marketplace governance &amp; compliance console reserved strictly for platform administrators.</p>'
        f'<ul class="mf-portal-list">'
        f'<li>Approve, reject, suspend &amp; reactivate pharmacies</li>'
        f'<li>Manage customer &amp; pharmacy owner accounts</li>'
        f'<li>Monitor inventory freshness, prices &amp; expiry</li>'
        f'<li>Audit platform logs without exposing credentials</li>'
        f'<li>Export CSV/Excel analytics &amp; handle complaints</li>'
        f'</ul></div>',
        container=c3,
    )
    st.page_link("portals/admin.py", label="Open Admin Portal →", icon="🛡️", width="stretch")

render_section_header(
    "Four Working AIML Capabilities",
    "Transparent, reproducible AI/ML modules integrated directly with live SQLite platform data.",
)

a1, a2, a3, a4 = st.columns(4)
aiml_cards = [
    ("🔎 Smart Search", "Corrects spelling typos like 'Paracetmol' to 'Paracetamol', supports Kannada terms, and keeps strengths like 500 mg vs 650 mg separate."),
    ("📈 ML Stock-Out", "Uses Scikit-learn Ridge Regression over historical sales to estimate future demand and stock-out dates, with a clear DEMO ESTIMATE fallback."),
    ("📷 Package OCR", "Applies Pillow enhancement + EasyOCR text extraction + RapidFuzz catalog matching for printed medicine cartons (never pill appearance only)."),
    ("🩺 Safe Health AI", "Deterministic rule-based symptom triage offering 4 safety outcomes, emergency 112/108 alerts, and strict non-diagnostic safety rules."),
]
for col, (title, body) in zip((a1, a2, a3, a4), aiml_cards):
    render_html(
        f'<div class="mf-card"><h4>{title}</h4><p style="font-size:0.9rem;margin:0;">{body}</p></div>',
        container=col,
    )

with st.expander("🔑 Hackathon Quick-Test Credentials (DEMO DATA)", expanded=False):
    dc1, dc2, dc3 = st.columns(3)
    with dc1:
        st.markdown("**Customer Portal (`/customer`)**\n- Mobile: `9876543210`\n- Password: `Customer@123`")
    with dc2:
        st.markdown("**Pharmacy Owner Portal (`/pharmacy`)**\n- Mobile: `9123456780`\n- Password: `Owner@123`")
    with dc3:
        st.markdown("**Admin Portal (`/admin`)**\n- Username: `admin`\n- Password: `Admin@123`")

render_bottom_demo_notice(
    text="Note: Availability should be confirmed with the pharmacy before visiting.",
    badge="Demo Data",
)
