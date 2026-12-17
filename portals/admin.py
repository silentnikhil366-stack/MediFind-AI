"""Dedicated Admin Portal (/admin) with Admin Registration, Admin Sign In, Forgot Password & JWT Governance."""

import streamlit as st
import streamlit.components.v1 as components

from admin.activity_logs import render_activity_logs
from admin.analytics import render_admin_analytics
from admin.customers import render_customer_management
from admin.dashboard import render_admin_overview, render_admin_settings, render_complaints_support
from admin.inventory_monitor import render_inventory_monitoring, render_medicine_monitoring
from admin.pharmacies import render_pharmacy_management
from admin.reservations import render_admin_reservations
from authentication.admin_client import admin_api_request
from authentication.auth import refresh_session_user
from authentication.otp_service import get_otp_provider_status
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


def _render_otp_countdown_widget(expires_epoch: int, resend_after_epoch: int, widget_uid: str = "otp") -> None:
    """Render live ticking 5-min OTP expiration and 30-sec Resend cooldown timer."""
    html_code = (
        f'<div style="font-family:Inter,Arial,sans-serif;display:flex;justify-content:space-between;'
        f'align-items:center;padding:8px 12px;border-radius:10px;background:#F0F9FF;'
        f'border:1px solid #BAE6FD;color:#0F172A;font-size:12.5px;font-weight:600;">'
        f'<span>⏳ Expires In: <strong id="exp-{widget_uid}" style="color:#0E5CD6;">--:--</strong></span>'
        f'<span>🔄 Resend Cooldown: <strong id="rsd-{widget_uid}" style="color:#0D9488;">Ready</strong></span>'
        f'</div>'
        f'<script>(function(){{'
        f'const expAt={int(expires_epoch)*1000};const rsdAt={int(resend_after_epoch)*1000};'
        f'function fmt(ms){{const s=Math.max(0,Math.ceil(ms/1000));const m=Math.floor(s/60);const r=s%60;return String(m).padStart(2,"0")+":"+String(r).padStart(2,"0");}}'
        f'function tick(){{const now=Date.now();const e=document.getElementById("exp-{widget_uid}");const r=document.getElementById("rsd-{widget_uid}");'
        f'if(e){{e.textContent=(expAt<=now)?"Expired":fmt(expAt-now);if(expAt<=now)e.style.color="#DC2626";}}'
        f'if(r){{r.textContent=(rsdAt<=now)?"Ready":Math.ceil((rsdAt-now)/1000)+"s";if(rsdAt<=now)r.style.color="#0E9F6E";}}}}'
        f'tick();setInterval(tick,1000);'
        f'}})();</script>'
    )
    components.html(html_code, height=44)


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
        subtitle="Authorized Admin Sign Up with dual Email & +91 SMS OTP, bcrypt encryption, JWT auth & Forgot Password.",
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
            f"<li><b>Authorized Sign Up:</b> Requires valid Email OTP, +91 Phone OTP &amp; Super-Admin Invitation or Approval.</li>"
            f"<li><b>bcrypt Security:</b> Enforces 8+ chars, uppercase, lowercase, digit &amp; special character.</li>"
            f"<li><b>5-Min Hashed OTP:</b> Single-use HMAC-SHA256 OTPs with 30s cooldown &amp; attempt lockouts.</li>"
            f"<li><b>JWT Route Guard:</b> Signed sessions revocable cleanly on Logout &amp; Password Reset.</li>"
            f"<li><b>RBAC Isolation:</b> Customers and pharmacy owners are blocked from admin routes.</li>"
            f"</ul></div>"
        )
        prov = get_otp_provider_status()
        if prov["email_configured"] and prov["sms_configured"]:
            st.success(f"OTP Gateways Ready: Email SMTP + SMS ({prov['sms_provider'].upper()}).")
        else:
            missing_list = list(dict.fromkeys(prov["email_missing_vars"] + prov["sms_missing_vars"]))
            st.warning(
                "Real Email/SMS OTP delivery requires credentials in `.env`. "
                f"Missing env vars: `{', '.join(missing_list)}`"
            )

    with col_auth:
        auth_view = st.session_state["admin_auth_view"]

        if auth_view == "login":
            render_callout(
                "Only approved authorized administrators can sign in. Requires Email ID, Password & real OTP verification.",
                kind="warning",
                title="Admin Login Policy",
            )
            with st.container(border=True):
                render_html('<div style="font-weight:800;font-size:1.08rem;color:#0B2545;margin-bottom:0.35rem;">🔐 Admin Sign In</div>')
                adm_email = st.text_input("Registered Email ID", placeholder="e.g., admin@medifind.ai", key="adm_login_email")
                show_login_pw = st.checkbox("👁️ Show Password", value=False, key="adm_login_show_pw")
                adm_pw = st.text_input(
                    "Password",
                    type=("default" if show_login_pw else "password"),
                    placeholder="Enter your password",
                    key="adm_login_pw",
                )

                b_send, b_resend, b_fp = st.columns([1.2, 1.35, 1.0])
                with b_send:
                    send_clicked = st.button("📩 Send OTP", key="adm_send_otp_btn", type="primary", width="stretch")
                with b_resend:
                    resend_clicked = st.button("🔄 Resend OTP", key="adm_resend_otp_btn", type="secondary", width="stretch")
                with b_fp:
                    if st.button("Forgot Password?", key="adm_goto_forgot_btn", type="secondary", width="stretch"):
                        st.session_state["admin_auth_view"] = "forgot"
                        st.rerun()

                if send_clicked or resend_clicked:
                    with st.spinner("Verifying credentials and sending real OTP..."):
                        code, data = admin_api_request(
                            "POST",
                            "/api/admin/login/send-otp",
                            payload={"email": adm_email, "password": adm_pw},
                        )
                    if code == 200:
                        st.session_state["adm_otp_challenge"] = data
                        st.session_state["adm_otp_verified"] = False
                        st.success(data.get("message", "OTP dispatched!"))
                    else:
                        st.error(data.get("message", "Could not send login OTP."))
                        if data.get("missing_env_vars"):
                            st.info("Configure `.env`: " + ", ".join(f"`{v}`" for v in data["missing_env_vars"]))

                active_ch = st.session_state.get("adm_otp_challenge")
                if active_ch:
                    sms_stat = "SMS (+91) Sent" if active_ch.get("sms_delivered") else "SMS Skipped/Pending"
                    mail_stat = "Email Sent" if active_ch.get("email_delivered") else "Email Skipped/Pending"
                    st.caption(f"Channels: **{mail_stat}** · **{sms_stat}** | Account: `{active_ch.get('email')}`")
                    _render_otp_countdown_widget(active_ch["expires_epoch"], active_ch["resend_after_epoch"], "login")

                v_inp, v_btn = st.columns([2.6, 1.4], vertical_alignment="bottom")
                with v_inp:
                    otp_entry = st.text_input("Enter OTP", max_chars=6, placeholder="6-digit OTP", key="adm_otp_code_input")
                with v_btn:
                    verify_clicked = st.button("✅ Verify OTP", key="adm_verify_otp_btn", type="secondary", width="stretch")

                if verify_clicked:
                    if not active_ch:
                        st.warning("Click **Send OTP** first to request your 6-digit code.")
                    else:
                        with st.spinner("Verifying OTP hash..."):
                            vc, vdata = admin_api_request(
                                "POST",
                                "/api/admin/otp/verify",
                                payload={"challenge_id": active_ch["challenge_id"], "otp": otp_entry, "purpose": "login"},
                            )
                        if vc == 200 and vdata.get("verified"):
                            st.session_state["adm_otp_verified"] = True
                            st.success(vdata.get("message", "OTP verified!"))
                        else:
                            st.session_state["adm_otp_verified"] = False
                            st.error(vdata.get("message", "Invalid or expired OTP."))

                if st.session_state.get("adm_otp_verified") and active_ch:
                    render_html(
                        '<div style="padding:0.5rem 0.8rem;border-radius:10px;background:#ECFDF5;'
                        'border:1px solid #A7F3D0;color:#065F46;font-weight:700;margin-bottom:0.55rem;">'
                        '✅ Identity OTP Verified &mdash; Ready to Sign In</div>'
                    )

                if st.button("🔐 Sign In", key="adm_final_login_btn", type="primary", width="stretch"):
                    if not active_ch or not st.session_state.get("adm_otp_verified"):
                        st.error("Please request and verify your 6-digit OTP before clicking Sign In.")
                    else:
                        with st.spinner("Signing in and issuing Admin JWT session..."):
                            lc, ldata = admin_api_request(
                                "POST",
                                "/api/admin/login/complete",
                                payload={
                                    "email": adm_email,
                                    "password": adm_pw,
                                    "challenge_id": active_ch["challenge_id"],
                                },
                            )
                        if lc == 200 and ldata.get("token"):
                            st.session_state["admin_jwt"] = ldata["token"]
                            st.session_state["auth_user"] = ldata["admin"]
                            st.session_state["admin_page"] = "Admin Overview"
                            st.session_state.pop("adm_otp_challenge", None)
                            st.session_state.pop("adm_otp_verified", None)
                            st.rerun()
                        else:
                            st.error(ldata.get("message", "Admin sign in failed."))

                st.divider()
                nav_l, nav_r = st.columns([2.2, 1.5], vertical_alignment="center")
                with nav_l:
                    st.caption("Don't have an account? Register with Super-Admin invitation or approval.")
                with nav_r:
                    if st.button("Register as Admin →", key="adm_goto_register_btn", type="secondary", width="stretch"):
                        st.session_state["admin_auth_view"] = "register"
                        st.rerun()

        elif auth_view == "register":
            render_callout(
                "Authorized Registration: Verify both Email OTP & +91 Phone OTP. Provide a Super-Admin Invitation Code for instant approval, or submit for Super-Admin review.",
                kind="info",
                title="Super-Admin Authorization Required",
            )
            with st.container(border=True):
                render_html('<div style="font-weight:800;font-size:1.08rem;color:#0B2545;margin-bottom:0.35rem;">🛡️ Admin Registration (Sign Up)</div>')
                r1, r2 = st.columns(2)
                with r1:
                    reg_name = st.text_input("Full Name", placeholder="e.g., Dr. Kavya Nair", key="adm_reg_name")
                with r2:
                    reg_code = st.text_input("Admin ID", placeholder="e.g., ADM-2026-02", key="adm_reg_code")

                p_pre, p_inp = st.columns([0.85, 3.25], vertical_alignment="center")
                with p_pre:
                    render_html(
                        '<div style="background:#EFF6FF;border:1px solid #BFDBFE;color:#0E5CD6;'
                        'font-weight:700;text-align:center;padding:0.52rem 0.4rem;border-radius:10px;margin-top:1.45rem;">🇮🇳 +91</div>'
                    )
                with p_inp:
                    reg_phone = st.text_input("Phone Number (+91)", placeholder="10-digit Indian mobile", key="adm_reg_phone")

                reg_email = st.text_input("Email ID", placeholder="e.g., admin.user@medifind.ai", key="adm_reg_email")

                show_reg_pw = st.checkbox("👁️ Show / Hide Password", value=False, key="adm_reg_show_pw")
                pw_type = "default" if show_reg_pw else "password"
                pw_c1, pw_c2 = st.columns(2)
                with pw_c1:
                    reg_pw = st.text_input("Create Password", type=pw_type, placeholder="8+ chars, A-Z, a-z, 0-9, !@#", key="adm_reg_pw")
                with pw_c2:
                    reg_conf_pw = st.text_input("Confirm Password", type=pw_type, placeholder="Re-enter password", key="adm_reg_conf_pw")
                _render_password_strength_meter(reg_pw, reg_conf_pw)

                # Email OTP Verification section
                st.markdown("##### 1. Email OTP Verification")
                eo1, eo2, eo3 = st.columns([1.2, 1.3, 1.2], vertical_alignment="bottom")
                with eo1:
                    if st.button("📧 Send Email OTP", key="adm_reg_send_email_btn", type="secondary", width="stretch"):
                        with st.spinner("Sending Email OTP..."):
                            ec, edata = admin_api_request("POST", "/api/admin/register/send-email-otp", payload={"email": reg_email})
                        if ec == 200:
                            st.session_state["adm_reg_email_ch"] = edata
                            st.session_state["adm_reg_email_verified"] = False
                            st.success(edata.get("message", "Email OTP sent!"))
                        else:
                            st.error(edata.get("message", "Failed to send Email OTP."))
                reg_em_ch = st.session_state.get("adm_reg_email_ch")
                with eo2:
                    em_otp_val = st.text_input("Email 6-digit OTP", max_chars=6, key="adm_reg_email_otp_in", label_visibility="collapsed", placeholder="Email OTP")
                with eo3:
                    if st.button("✅ Verify Email OTP", key="adm_reg_ver_email_btn", type="secondary", width="stretch"):
                        if not reg_em_ch:
                            st.warning("Send Email OTP first.")
                        else:
                            vc, vdata = admin_api_request(
                                "POST",
                                "/api/admin/register/verify-email-otp",
                                payload={"reg_otp_id": reg_em_ch["reg_otp_id"], "email": reg_email, "otp": em_otp_val},
                            )
                            if vc == 200 and vdata.get("verified"):
                                st.session_state["adm_reg_email_verified"] = True
                                st.success(vdata["message"])
                            else:
                                st.session_state["adm_reg_email_verified"] = False
                                st.error(vdata.get("message", "Email OTP failed."))
                if reg_em_ch and not st.session_state.get("adm_reg_email_verified"):
                    _render_otp_countdown_widget(reg_em_ch["expires_epoch"], reg_em_ch["resend_after_epoch"], "reg_em")
                if st.session_state.get("adm_reg_email_verified"):
                    st.success("✅ Email Verification Status: Verified")

                # Phone (+91) OTP Verification section
                st.markdown("##### 2. Phone OTP Verification (+91)")
                po1, po2, po3 = st.columns([1.2, 1.3, 1.2], vertical_alignment="bottom")
                with po1:
                    if st.button("📱 Send Phone OTP", key="adm_reg_send_phone_btn", type="secondary", width="stretch"):
                        with st.spinner("Sending +91 SMS OTP..."):
                            pc, pdata = admin_api_request("POST", "/api/admin/register/send-phone-otp", payload={"phone": reg_phone})
                        if pc == 200:
                            st.session_state["adm_reg_phone_ch"] = pdata
                            st.session_state["adm_reg_phone_verified"] = False
                            st.success(pdata.get("message", "Phone OTP sent!"))
                        else:
                            st.error(pdata.get("message", "Failed to send SMS OTP."))
                reg_ph_ch = st.session_state.get("adm_reg_phone_ch")
                with po2:
                    ph_otp_val = st.text_input("Phone 6-digit OTP", max_chars=6, key="adm_reg_phone_otp_in", label_visibility="collapsed", placeholder="Phone OTP")
                with po3:
                    if st.button("✅ Verify Phone OTP", key="adm_reg_ver_phone_btn", type="secondary", width="stretch"):
                        if not reg_ph_ch:
                            st.warning("Send Phone OTP first.")
                        else:
                            pvc, pvdata = admin_api_request(
                                "POST",
                                "/api/admin/register/verify-phone-otp",
                                payload={"reg_otp_id": reg_ph_ch["reg_otp_id"], "phone": reg_phone, "otp": ph_otp_val},
                            )
                            if pvc == 200 and pvdata.get("verified"):
                                st.session_state["adm_reg_phone_verified"] = True
                                st.success(pvdata["message"])
                            else:
                                st.session_state["adm_reg_phone_verified"] = False
                                st.error(pvdata.get("message", "Phone OTP failed."))
                if reg_ph_ch and not st.session_state.get("adm_reg_phone_verified"):
                    _render_otp_countdown_widget(reg_ph_ch["expires_epoch"], reg_ph_ch["resend_after_epoch"], "reg_ph")
                if st.session_state.get("adm_reg_phone_verified"):
                    st.success("✅ Phone (+91) Verification Status: Verified")

                inv_code = st.text_input(
                    "Super-Admin Invitation Code (Optional — leave blank to request Super-Admin approval)",
                    placeholder="e.g., INV-XXXX-YYYY",
                    key="adm_reg_invite_code",
                )

                if st.button("🛡️ Register Admin", key="adm_register_submit_btn", type="primary", width="stretch"):
                    if not reg_em_ch or not st.session_state.get("adm_reg_email_verified"):
                        st.error("Please verify your Email OTP before registering.")
                    elif not reg_ph_ch or not st.session_state.get("adm_reg_phone_verified"):
                        st.error("Please verify your Phone (+91) OTP before registering.")
                    else:
                        with st.spinner("Creating Admin account with bcrypt encryption..."):
                            rc, rdata = admin_api_request(
                                "POST",
                                "/api/admin/register",
                                payload={
                                    "full_name": reg_name,
                                    "admin_code": reg_code,
                                    "phone": reg_phone,
                                    "email": reg_email,
                                    "password": reg_pw,
                                    "confirm_password": reg_conf_pw,
                                    "email_reg_otp_id": reg_em_ch["reg_otp_id"],
                                    "phone_reg_otp_id": reg_ph_ch["reg_otp_id"],
                                    "invitation_code": inv_code,
                                },
                            )
                        if rc == 201:
                            st.success(rdata["message"])
                            st.session_state.pop("adm_reg_email_ch", None)
                            st.session_state.pop("adm_reg_email_verified", None)
                            st.session_state.pop("adm_reg_phone_ch", None)
                            st.session_state.pop("adm_reg_phone_verified", None)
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
            # Forgot Password View
            render_callout(
                "Reset your administrator password by verifying a real 6-digit OTP sent to your registered Email & +91 Mobile.",
                kind="info",
                title="Administrator Password Recovery",
            )
            with st.container(border=True):
                render_html('<div style="font-weight:800;font-size:1.08rem;color:#0B2545;margin-bottom:0.35rem;">🔑 Forgot Password</div>')
                fp_email = st.text_input("Registered Email ID", placeholder="e.g., admin@medifind.ai", key="adm_fp_email")
                f_b1, f_b2 = st.columns(2)
                with f_b1:
                    fp_send = st.button("📩 Send Reset OTP", key="adm_fp_send_btn", type="primary", width="stretch")
                with f_b2:
                    fp_resend = st.button("🔄 Resend OTP", key="adm_fp_resend_btn", type="secondary", width="stretch")

                if fp_send or fp_resend:
                    with st.spinner("Sending password-reset OTP..."):
                        rc, rdata = admin_api_request("POST", "/api/admin/forgot-password/request", payload={"email": fp_email})
                    if rc == 200:
                        st.session_state["adm_reset_challenge"] = rdata
                        st.session_state["adm_reset_verified"] = False
                        st.success(rdata.get("message", "Reset OTP sent!"))
                    else:
                        st.error(rdata.get("message", "Could not send password reset OTP."))

                reset_ch = st.session_state.get("adm_reset_challenge")
                if reset_ch:
                    _render_otp_countdown_widget(reset_ch["expires_epoch"], reset_ch["resend_after_epoch"], "forgot")

                f_o1, f_o2 = st.columns([2.5, 1.4], vertical_alignment="bottom")
                with f_o1:
                    fp_otp = st.text_input("Enter OTP", max_chars=6, placeholder="6-digit OTP", key="adm_fp_otp")
                with f_o2:
                    if st.button("✅ Verify OTP", key="adm_fp_ver_btn", type="secondary", width="stretch"):
                        if not reset_ch:
                            st.warning("Click **Send Reset OTP** first.")
                        else:
                            fvc, fvdata = admin_api_request(
                                "POST",
                                "/api/admin/otp/verify",
                                payload={"challenge_id": reset_ch["challenge_id"], "otp": fp_otp, "purpose": "password_reset"},
                            )
                            if fvc == 200 and fvdata.get("verified"):
                                st.session_state["adm_reset_verified"] = True
                                st.success(fvdata["message"])
                            else:
                                st.session_state["adm_reset_verified"] = False
                                st.error(fvdata.get("message", "Invalid or expired OTP."))

                show_fp_pw = st.checkbox("👁️ Show / Hide New Password", value=False, key="adm_fp_show_pw")
                fp_type = "default" if show_fp_pw else "password"
                fp_new_pw = st.text_input("New Password", type=fp_type, placeholder="8+ chars, A-Z, a-z, 0-9, !@#", key="adm_fp_new_pw")
                fp_conf_pw = st.text_input("Confirm New Password", type=fp_type, placeholder="Re-enter new password", key="adm_fp_conf_pw")
                _render_password_strength_meter(fp_new_pw, fp_conf_pw)

                if st.button("🔁 Update Admin Password", key="adm_fp_reset_btn", type="primary", width="stretch"):
                    if not reset_ch:
                        st.warning("Click **Send Reset OTP** first.")
                    else:
                        with st.spinner("Updating password with bcrypt..."):
                            rsc, rsdata = admin_api_request(
                                "POST",
                                "/api/admin/forgot-password/reset",
                                payload={
                                    "email": fp_email,
                                    "challenge_id": reset_ch["challenge_id"],
                                    "otp": fp_otp if not st.session_state.get("adm_reset_verified") else "",
                                    "new_password": fp_new_pw,
                                    "confirm_password": fp_conf_pw,
                                },
                            )
                        if rsc == 200:
                            st.session_state.pop("adm_reset_challenge", None)
                            st.session_state.pop("adm_reset_verified", None)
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
