"""Dedicated Admin Portal (/admin) with Name, Email, +91 Phone Authentication, Registration & JWT Governance."""

import streamlit as st

from admin.activity_logs import render_activity_logs
from admin.analytics import render_admin_analytics
from admin.customers import render_customer_management
from admin.dashboard import render_admin_overview, render_admin_settings, render_complaints_support
from admin.inventory_monitor import render_inventory_monitoring, render_medicine_monitoring
from admin.pharmacies import render_pharmacy_management
from admin.reservations import render_admin_reservations
from authentication.admin_client import admin_api_request
from authentication.auth import refresh_session_user
from authentication.security import check_role_access
from database.db import fetch_one
from portals.shared import (
    logout_user,
    render_portal_nav_strip,
    render_role_restricted_notice,
    sync_portal_page,
)
from utils.ui_components import (
    PORTAL_SVGS,
    asset_data_uri,
    render_brand_sidebar_header,
    render_callout,
    render_html,
    render_sidebar_footer_art,
    render_sidebar_pill_menu,
    render_soft_hero,
    render_top_brand_bar,
    render_user_topbar,
    svg_img_tag,
)
from utils.validators import evaluate_admin_password_strength


def _render_password_strength_meter(password: str, confirm_password: str = "") -> None:
    """Render live visual password strength bar and checklist for strong admin passwords."""
    res = evaluate_admin_password_strength(password)
    score = int(res["score"])
    label = str(res["label"])
    checks = res["checks"]
    pct = int((score / 5) * 100)
    bar_color = "#DC2626" if score <= 2 else "#F59E0B" if score == 3 else "#0E5CD6" if score == 4 else "#0E9F6E"

    def _chk(ok: bool, text: str) -> str:
        color = "#065F46" if ok else "#64748B"
        mark = "✓" if ok else "•"
        return f'<span style="color:{color};margin-right:0.65rem;font-size:0.78rem;font-weight:600;">{mark} {text}</span>'

    rules_html = (
        _chk(bool(checks["length_8"]), "8+ chars")
        + _chk(bool(checks["uppercase"]), "A-Z")
        + _chk(bool(checks["lowercase"]), "a-z")
        + _chk(bool(checks["digit"]), "0-9")
        + _chk(bool(checks["special"]), "Special")
    )
    render_html(
        f'<div style="background:#F8FAFC;border:1px solid #E2E8F0;border-radius:10px;padding:0.5rem 0.7rem;margin:0.35rem 0 0.55rem 0;">'
        f'<div style="display:flex;justify-content:space-between;font-size:0.8rem;font-weight:700;color:#0F172A;margin-bottom:0.25rem;">'
        f'<span>Password Strength</span><span style="color:{bar_color};">{label} ({score}/5)</span></div>'
        f'<div style="height:6px;background:#E2E8F0;border-radius:999px;overflow:hidden;margin-bottom:0.35rem;">'
        f'<div style="width:{pct}%;height:100%;background:{bar_color};border-radius:999px;"></div></div>'
        f'<div>{rules_html}</div></div>'
    )
    if confirm_password and password != confirm_password:
        st.error("Password and Confirm Password do not match.")


ADMIN_NAV_ITEMS = [
    ("Admin Overview", "🛡️"),
    ("Customer Management", "👥"),
    ("Pharmacy Management", "🏥"),
    ("Medicine Monitoring", "💊"),
    ("Inventory Monitoring", "📋"),
    ("Reservation Management", "📦"),
    ("Activity Logs", "📜"),
    ("Reports and Analytics", "📊"),
    ("Complaints and Support", "🛟"),
    ("Settings", "⚙️"),
    ("Logout", "🚪"),
]

session_user = refresh_session_user(st.session_state.get("auth_user"))
if session_user and session_user.get("role") == "admin":
    jwt_token = st.session_state.get("admin_jwt", "")
    if not jwt_token:
        session_user = None
    else:
        status_me, _ = admin_api_request("GET", "/api/admin/me", jwt_token=jwt_token)
        if status_me != 200:
            st.session_state.pop("admin_jwt", None)
            session_user = None
st.session_state["auth_user"] = session_user

if session_user is None:
    render_brand_sidebar_header("Admin Control Portal")
    st.sidebar.page_link("portals/home.py", label="MediFind AI Home", icon="🏥", width="stretch")
    st.sidebar.page_link("portals/customer.py", label="Customer Portal", icon="🛒", width="stretch")
    st.sidebar.page_link("portals/pharmacy.py", label="Pharmacy Portal", icon="💊", width="stretch")
    render_sidebar_footer_art()

    render_top_brand_bar("admin")
    render_portal_nav_strip("admin")
    render_soft_hero(
        headline_prefix="Medical Connect with AI —",
        headline_accent="Admin Authentication Portal",
        subtitle="Authorized Admin Sign In & Sign Up using Full Name, Email ID, +91 Phone Number, bcrypt security & JWT auth.",
        tone="admin",
        accent_color="blue",
        show_doctor=True,
    )

    if "admin_auth_view" not in st.session_state:
        st.session_state["admin_auth_view"] = "login"

    col_info, col_auth = st.columns([0.95, 1.5])
    with col_info:
        logo_uri = asset_data_uri("logo.webp") or asset_data_uri("logo.png")
        logo_img = (
            f'<img src="{logo_uri}" width="46" height="46" alt="Medical Connect with AI" style="border-radius:12px;" />'
            if logo_uri
            else svg_img_tag(PORTAL_SVGS["admin"], 44, 44, "Admin Portal")
        )
        render_html(
            f'<div class="mf-card">'
            f'<div style="display:flex;align-items:center;gap:0.75rem;margin-bottom:0.75rem;">{logo_img}'
            f'<div><h3 style="margin:0;">Medical Connect with AI</h3>'
            f'<small style="color:#0E5CD6;font-weight:700;">MediFind AI &bull; Authorized Admin Security</small></div></div>'
            f'<ul class="mf-portal-list">'
            f"<li><b>Direct Identity Login:</b> Verifies Admin Full Name, Email ID, +91 Phone Number &amp; Password directly (no OTP required).</li>"
            f"<li><b>bcrypt Security:</b> Enforces 8+ chars, uppercase, lowercase, digit &amp; special character.</li>"
            f"<li><b>Authorized Sign Up:</b> Registers with Full Name, Email ID &amp; +91 Phone Number (Super-Admin approval for new accounts).</li>"
            f"<li><b>JWT Route Guard:</b> Signed sessions revocable cleanly on Logout &amp; Password Reset.</li>"
            f"<li><b>RBAC Isolation:</b> Customers and pharmacy owners are blocked from admin routes.</li>"
            f"</ul></div>"
        )
        st.info(
            "**Default Demo Admin (DEMO DATA):**\n\n"
            "• **Name:** `MediFind Platform Admin`\n"
            "• **Email:** `admin@medifind.ai`\n"
            "• **Phone:** `9000000001`\n"
            "• **Password:** `Admin@123`"
        )
        db_code, db_info = admin_api_request("GET", "/api/db/health")
        if db_code == 200 and db_info.get("connected"):
            db_label = str(db_info.get("backend", "mysql")).upper()
            db_target = (
                f"{db_info.get('host')}:{db_info.get('port')}/{db_info.get('database')}"
                if db_label == "MYSQL"
                else str(db_info.get("database", "medifind.db"))
            )
            st.success(f"Database Connected: {db_label} (`{db_target}`, {db_info.get('latency_ms', 0)} ms)")
        else:
            st.error(f"Database Connection Issue: {db_info.get('error', 'Check .env database credentials.')}")

    with col_auth:
        auth_view = st.session_state["admin_auth_view"]

        if auth_view == "login":
            render_callout(
                "Only approved authorized administrators can sign in. Enter your registered Name, Email ID, +91 Phone Number, and Password.",
                kind="warning",
                title="Admin Login Policy",
            )
            with st.container(border=True):
                render_html('<div style="font-weight:800;font-size:1.08rem;color:#0B2545;margin-bottom:0.35rem;">🔐 Admin Sign In</div>')
                show_login_pw = st.checkbox("👁️ Show Password", value=False, key="adm_login_show_pw")
                with st.form("adm_direct_login_form"):
                    adm_name = st.text_input("Full Name", placeholder="e.g., MediFind Platform Admin", key="adm_login_name")
                    adm_email = st.text_input("Email ID", placeholder="e.g., admin@medifind.ai", key="adm_login_email")

                    lp_pre, lp_inp = st.columns([0.85, 3.25], vertical_alignment="center")
                    with lp_pre:
                        render_html(
                            '<div style="background:#EFF6FF;border:1px solid #BFDBFE;color:#0E5CD6;'
                            'font-weight:700;text-align:center;padding:0.52rem 0.4rem;border-radius:10px;margin-top:1.45rem;">🇮🇳 +91</div>'
                        )
                    with lp_inp:
                        adm_phone = st.text_input("Phone Number (+91)", placeholder="10-digit Indian mobile (e.g., 9000000001)", key="adm_login_phone")

                    adm_pw = st.text_input(
                        "Password",
                        type=("default" if show_login_pw else "password"),
                        placeholder="Enter your password",
                        key="adm_login_pw",
                    )
                    signin_clicked = st.form_submit_button("🔐 Sign In", key="adm_final_login_btn", type="primary", width="stretch")

                if signin_clicked:
                    with st.spinner("Verifying Name, Email ID, +91 Phone & Password..."):
                        lc, ldata = admin_api_request(
                            "POST",
                            "/api/admin/login/direct",
                            payload={
                                "full_name": adm_name,
                                "email": adm_email,
                                "phone": adm_phone,
                                "password": adm_pw,
                            },
                        )
                    if lc == 200 and ldata.get("token"):
                        st.session_state["admin_jwt"] = ldata["token"]
                        st.session_state["auth_user"] = ldata["admin"]
                        st.session_state["admin_page"] = "Admin Overview"
                        st.rerun()
                    else:
                        st.error(ldata.get("message", "Admin sign in failed."))

                st.divider()
                nav_l, nav_r, nav_fp = st.columns([1.8, 1.3, 1.1], vertical_alignment="center")
                with nav_l:
                    st.caption("Need an admin account or reset?")
                with nav_r:
                    if st.button("Register as Admin →", key="adm_goto_register_btn", type="secondary", width="stretch"):
                        st.session_state["admin_auth_view"] = "register"
                        st.rerun()
                with nav_fp:
                    if st.button("Forgot Password?", key="adm_goto_forgot_btn", type="secondary", width="stretch"):
                        st.session_state["admin_auth_view"] = "forgot"
                        st.rerun()

        elif auth_view == "register":
            render_callout(
                "Register as Admin: Enter your Full Name, Email ID, and +91 Phone Number, then create a strong password. Submitted accounts await Super-Admin approval.",
                kind="info",
                title="Admin Account Registration",
            )
            with st.container(border=True):
                render_html('<div style="font-weight:800;font-size:1.08rem;color:#0B2545;margin-bottom:0.35rem;">🛡️ Admin Registration (Sign Up)</div>')
                reg_name = st.text_input("Full Name", placeholder="e.g., Dr. Kavya Nair", key="adm_reg_name")

                reg_email = st.text_input("Email ID", placeholder="e.g., admin.user@medifind.ai", key="adm_reg_email")

                p_pre, p_inp = st.columns([0.85, 3.25], vertical_alignment="center")
                with p_pre:
                    render_html(
                        '<div style="background:#EFF6FF;border:1px solid #BFDBFE;color:#0E5CD6;'
                        'font-weight:700;text-align:center;padding:0.52rem 0.4rem;border-radius:10px;margin-top:1.45rem;">🇮🇳 +91</div>'
                    )
                with p_inp:
                    reg_phone = st.text_input("Phone Number (+91)", placeholder="10-digit Indian mobile", key="adm_reg_phone")

                show_reg_pw = st.checkbox("👁️ Show / Hide Password", value=False, key="adm_reg_show_pw")
                pw_type = "default" if show_reg_pw else "password"
                pw_c1, pw_c2 = st.columns(2)
                with pw_c1:
                    reg_pw = st.text_input("Create Password", type=pw_type, placeholder="8+ chars, A-Z, a-z, 0-9, !@#", key="adm_reg_pw")
                with pw_c2:
                    reg_conf_pw = st.text_input("Confirm Password", type=pw_type, placeholder="Re-enter password", key="adm_reg_conf_pw")
                _render_password_strength_meter(reg_pw, reg_conf_pw)

                if st.button("🛡️ Register Admin", key="adm_register_submit_btn", type="primary", width="stretch"):
                    with st.spinner("Creating Admin account with bcrypt encryption..."):
                        rc, rdata = admin_api_request(
                            "POST",
                            "/api/admin/register/direct",
                            payload={
                                "full_name": reg_name,
                                "phone": reg_phone,
                                "email": reg_email,
                                "password": reg_pw,
                                "confirm_password": reg_conf_pw,
                            },
                        )
                    if rc == 201:
                        st.success(rdata["message"])
                    else:
                        st.error(rdata.get("message", "Admin registration failed."))

                st.divider()
                nv1, nv2 = st.columns([2.2, 1.5], vertical_alignment="center")
                with nv1:
                    st.caption("Already have an account?")
                with nv2:
                    if st.button("← Sign In", key="adm_reg_to_login_btn", type="secondary", width="stretch"):
                        st.session_state["admin_auth_view"] = "login"
                        st.rerun()

        else:
            # Forgot Password View (OTP-free Name + Email + Phone verification)
            render_callout(
                "Reset your administrator password by confirming your registered Name, Email ID, and +91 Phone Number.",
                kind="info",
                title="Administrator Password Recovery",
            )
            with st.container(border=True):
                render_html('<div style="font-weight:800;font-size:1.08rem;color:#0B2545;margin-bottom:0.35rem;">🔑 Forgot Password</div>')
                fp_name = st.text_input("Full Name", placeholder="e.g., MediFind Platform Admin", key="adm_fp_name")
                fp_email = st.text_input("Registered Email ID", placeholder="e.g., admin@medifind.ai", key="adm_fp_email")

                fp_pre, fp_inp = st.columns([0.85, 3.25], vertical_alignment="center")
                with fp_pre:
                    render_html(
                        '<div style="background:#EFF6FF;border:1px solid #BFDBFE;color:#0E5CD6;'
                        'font-weight:700;text-align:center;padding:0.52rem 0.4rem;border-radius:10px;margin-top:1.45rem;">🇮🇳 +91</div>'
                    )
                with fp_inp:
                    fp_phone = st.text_input("Registered Phone Number (+91)", placeholder="10-digit Indian mobile", key="adm_fp_phone")

                show_fp_pw = st.checkbox("👁️ Show / Hide New Password", value=False, key="adm_fp_show_pw")
                fp_type = "default" if show_fp_pw else "password"
                fp_new_pw = st.text_input("New Password", type=fp_type, placeholder="8+ chars, A-Z, a-z, 0-9, !@#", key="adm_fp_new_pw")
                fp_conf_pw = st.text_input("Confirm New Password", type=fp_type, placeholder="Re-enter new password", key="adm_fp_conf_pw")
                _render_password_strength_meter(fp_new_pw, fp_conf_pw)

                if st.button("🔁 Update Admin Password", key="adm_fp_reset_btn", type="primary", width="stretch"):
                    with st.spinner("Updating password with bcrypt..."):
                        rsc, rsdata = admin_api_request(
                            "POST",
                            "/api/admin/forgot-password/direct",
                            payload={
                                "full_name": fp_name,
                                "email": fp_email,
                                "phone": fp_phone,
                                "new_password": fp_new_pw,
                                "confirm_password": fp_conf_pw,
                            },
                        )
                    if rsc == 200:
                        st.success(rsdata.get("message", "Password updated successfully!"))
                    else:
                        st.error(rsdata.get("message", "Password reset failed."))

                st.divider()
                if st.button("← Back to Sign In", key="adm_fp_to_login_btn", type="secondary", width="stretch"):
                    st.session_state["admin_auth_view"] = "login"
                    st.rerun()

elif not check_role_access(session_user, ("admin",)):
    render_brand_sidebar_header("Access Restricted", session_user)
    render_top_brand_bar("admin", session_user)
    render_role_restricted_notice(session_user, "the Admin Control Portal (/admin)")

else:
    render_brand_sidebar_header("Admin Central Control", session_user)
    current = sync_portal_page("admin_nav", "admin_page", "Admin Overview")
    chosen = render_sidebar_pill_menu(ADMIN_NAV_ITEMS, current, "admin_sb")
    if chosen != current:
        st.session_state["admin_page"] = chosen
        st.rerun()

    render_sidebar_footer_art("admin_nav", "Complaints and Support")
    st.sidebar.page_link("portals/home.py", label="MediFind AI Home", icon="🏥", width="stretch")

    alert_row = fetch_one("SELECT COUNT(*) AS c FROM Pharmacies WHERE status = 'Pending'") or {}
    render_user_topbar("Admin Control Center", "/admin", session_user, alert_count=int(alert_row.get("c", 0)))

    if current == "Logout":
        jwt_tok = st.session_state.get("admin_jwt", "")
        if jwt_tok:
            admin_api_request("POST", "/api/admin/logout", jwt_token=jwt_tok)
        logout_user()
        st.rerun()
    elif current == "Admin Overview":
        render_admin_overview(session_user)
    elif current == "Customer Management":
        render_customer_management(session_user)
    elif current == "Pharmacy Management":
        render_pharmacy_management(session_user)
    elif current == "Medicine Monitoring":
        render_medicine_monitoring(session_user)
    elif current == "Inventory Monitoring":
        render_inventory_monitoring(session_user)
    elif current == "Reservation Management":
        render_admin_reservations(session_user)
    elif current == "Activity Logs":
        render_activity_logs(session_user)
    elif current == "Reports and Analytics":
        render_admin_analytics(session_user)
    elif current == "Complaints and Support":
        render_complaints_support(session_user)
    elif current == "Settings":
        render_admin_settings(session_user)
