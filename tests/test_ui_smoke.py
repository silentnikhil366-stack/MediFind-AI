"""Streamlit multi-portal UI, HTML-rendering integrity & RBAC tests across /, /customer, /pharmacy, /admin."""

from pathlib import Path
import re

from streamlit.testing.v1 import AppTest

from database.sample_data import seed_demo_data
from database.schema import init_db

APP_PATH = str(Path(__file__).resolve().parent.parent / "app.py")


def _assert_no_raw_html_markdown_leak(at: AppTest, context_label: str) -> None:
    """Verify no st.markdown call contains indented lines that CommonMark parses as HTML code blocks."""
    for el in list(at.markdown) + list(at.sidebar.markdown):
        val = str(el.value or "")
        if "<" in val and ">" in val:
            for line in val.splitlines():
                assert not re.match(r"^\s{4,}<", line), (
                    f"[{context_label}] Indented HTML line would render as raw code block: {line[:80]}"
                )
            assert "```html" not in val.lower(), f"[{context_label}] Found fenced HTML code block in UI markdown."


def test_landing_and_three_portals_render_and_enforce_rbac(tmp_path: Path, monkeypatch):
    """Verify /, /customer, /pharmacy, /admin portals, HTML rendering, interactive logins, and RBAC isolation."""
    test_db = str(tmp_path / "ui_portals.db")
    monkeypatch.setenv("MEDIFIND_DB_PATH", test_db)
    init_db(test_db)
    seed_demo_data(test_db)

    # 1. Landing page (/) renders cleanly with zero raw HTML leaks
    at_home = AppTest.from_file(APP_PATH, default_timeout=20)
    at_home.run()
    assert not at_home.exception
    _assert_no_raw_html_markdown_leak(at_home, "Landing /")

    # 2. Customer Portal (/customer): login -> Smart Search -> all customer pages -> RBAC block on /pharmacy & /admin
    at_cust = AppTest.from_file(APP_PATH, default_timeout=20)
    at_cust.run()
    at_cust.switch_page("portals/customer.py").run()
    assert not at_cust.exception
    _assert_no_raw_html_markdown_leak(at_cust, "Customer Login")

    at_cust.text_input[0].set_value("9876543210")
    at_cust.text_input[1].set_value("Customer@123")
    at_cust.button[0].click().run()
    assert not at_cust.exception
    assert at_cust.session_state["auth_user"]["role"] == "customer"

    sidebar_labels = [b.label for b in at_cust.sidebar.button]
    assert not any("Medicine Search" in lbl or "Nearby Pharmacies" in lbl for lbl in sidebar_labels)

    for page in [
        "Home",
        "Medicine Scanner",
        "AI Health Assistant",
        "My Reservations",
        "Profile",
    ]:
        at_cust.session_state["cust_nav"] = page
        at_cust.run()
        assert not at_cust.exception, f"Customer page '{page}' raised exception: {at_cust.exception}"
        _assert_no_raw_html_markdown_leak(at_cust, f"Customer:{page}")
        if page == "Home":
            search_inputs = [ti for ti in at_cust.text_input if "Paracetmol" in (ti.placeholder or "")]
            assert len(search_inputs) == 1
            search_inputs[0].set_value("Paracetmol").run()
            assert not at_cust.exception
            _assert_no_raw_html_markdown_leak(at_cust, "Customer:HomeSearchResults")
            assert "Paracetamol" in " ".join(str(el.value) for el in at_cust.info)

    # RBAC: logged-in customer blocked on /pharmacy and /admin
    at_cust.switch_page("portals/pharmacy.py").run()
    assert not at_cust.exception
    _assert_no_raw_html_markdown_leak(at_cust, "RBAC:Customer->Pharmacy")
    assert any("Role-Based Access Control" in str(m.value) for m in at_cust.markdown)

    at_cust.switch_page("portals/admin.py").run()
    assert not at_cust.exception
    _assert_no_raw_html_markdown_leak(at_cust, "RBAC:Customer->Admin")
    assert any("Role-Based Access Control" in str(m.value) for m in at_cust.markdown)

    # 3. Pharmacy Owner Portal (/pharmacy): login -> all owner pages -> RBAC block on /admin
    at_own = AppTest.from_file(APP_PATH, default_timeout=20)
    at_own.run()
    at_own.switch_page("portals/pharmacy.py").run()
    assert not at_own.exception
    _assert_no_raw_html_markdown_leak(at_own, "Owner Login")

    at_own.text_input[0].set_value("9123456780")
    at_own.text_input[1].set_value("Owner@123")
    at_own.button[0].click().run()
    assert not at_own.exception
    assert at_own.session_state["auth_user"]["role"] == "pharmacy_owner"
    assert bool(at_own.session_state["pharmacy_jwt"])

    for page in [
        "Dashboard",
        "Medicine Management",
        "Inventory Management",
        "Suppliers & Purchases",
        "Reservations",
        "Record Sales",
        "AI Stock Prediction",
        "Low Stock Alerts",
        "Sales Analytics",
        "Pharmacy Profile",
        "Add Medicine",
        "Stock Prediction",
    ]:
        at_own.session_state["owner_nav"] = page
        at_own.run()
        assert not at_own.exception, f"Owner page '{page}' raised exception: {at_own.exception}"
        _assert_no_raw_html_markdown_leak(at_own, f"Owner:{page}")

    # RBAC: logged-in owner blocked on /admin
    at_own.switch_page("portals/admin.py").run()
    assert not at_own.exception
    assert any("Role-Based Access Control" in str(m.value) for m in at_own.markdown)

    # 4. Admin Portal (/admin): Email + Password + Show/Hide + Register nav + OTP send/verify + invalid OTP rejection + JWT login -> all admin pages + logout
    captured_otp: dict[str, str] = {}
    monkeypatch.setenv("ADMIN_API_BASE_URL", "http://127.0.0.1:59999")
    monkeypatch.setenv("ADMIN_JWT_SECRET", "ui_test_jwt_secret_key_987654")
    monkeypatch.setenv("ADMIN_OTP_SECRET", "ui_test_otp_secret_key_987654")
    monkeypatch.setattr(
        "authentication.admin_auth.send_sms_otp",
        lambda phone_e164, otp_code, **kw: (captured_otp.update({"sms": otp_code}) or True, f"Sent SMS to {phone_e164}", []),
    )
    monkeypatch.setattr(
        "authentication.admin_auth.send_email_otp",
        lambda recipient_email, otp_code, **kw: (captured_otp.update({"email": otp_code}) or True, f"Sent Email to {recipient_email}", []),
    )

    at_adm = AppTest.from_file(APP_PATH, default_timeout=25)
    at_adm.run()
    at_adm.switch_page("portals/admin.py").run()
    assert not at_adm.exception
    _assert_no_raw_html_markdown_leak(at_adm, "Admin Login")

    # Verify Register as Admin link -> Registration view -> Back to Sign In link
    next(b for b in at_adm.button if b.key == "adm_goto_register_btn").click().run()
    assert not at_adm.exception
    _assert_no_raw_html_markdown_leak(at_adm, "Admin Register")
    assert at_adm.session_state["admin_auth_view"] == "register"
    next(b for b in at_adm.button if b.key == "adm_reg_to_login_btn").click().run()
    assert not at_adm.exception
    assert at_adm.session_state["admin_auth_view"] == "login"

    # Admin Sign In via Email + Password + OTP
    next(t for t in at_adm.text_input if t.key == "adm_login_email").set_value("admin@medifind.ai")
    next(t for t in at_adm.text_input if t.key == "adm_login_pw").set_value("Admin@123")
    next(b for b in at_adm.button if b.key == "adm_send_otp_btn").click().run()
    assert not at_adm.exception
    assert len(captured_otp.get("email", "")) == 6
    assert captured_otp["sms"] == captured_otp["email"]

    # Reject wrong OTP first
    bad_code = "000000" if captured_otp["email"] != "000000" else "999999"
    next(t for t in at_adm.text_input if t.key == "adm_otp_code_input").set_value(bad_code)
    next(b for b in at_adm.button if b.key == "adm_verify_otp_btn").click().run()
    assert not at_adm.exception
    assert any("Invalid OTP" in str(el.value) for el in at_adm.error)

    # Verify real OTP & complete Sign In
    next(t for t in at_adm.text_input if t.key == "adm_otp_code_input").set_value(captured_otp["email"])
    next(b for b in at_adm.button if b.key == "adm_verify_otp_btn").click().run()
    assert not at_adm.exception
    assert at_adm.session_state["adm_otp_verified"] is True

    next(b for b in at_adm.button if b.key == "adm_final_login_btn").click().run()
    assert not at_adm.exception
    assert at_adm.session_state["auth_user"]["role"] == "admin"
    assert at_adm.session_state["admin_jwt"]

    for page in [
        "Admin Overview",
        "Customer Management",
        "Pharmacy Management",
        "Medicine Monitoring",
        "Inventory Monitoring",
        "Reservation Management",
        "Activity Logs",
        "Reports and Analytics",
        "Complaints and Support",
        "Settings",
    ]:
        at_adm.session_state["admin_nav"] = page
        at_adm.run()
        assert not at_adm.exception, f"Admin page '{page}' raised exception: {at_adm.exception}"
        _assert_no_raw_html_markdown_leak(at_adm, f"Admin:{page}")

    # Secure logout revokes JWT cleanly
    at_adm.session_state["admin_nav"] = "Logout"
    at_adm.run()
    assert not at_adm.exception
    assert at_adm.session_state["auth_user"] is None


def test_unified_home_search_within_5km_ordered_and_integrated_scanner() -> None:
    """Verify unified Customer Home: removed separate search/nearby nav, integrated scanner link, 5 km ordered medicals, details, reserve, and no-match fallback."""
    app = AppTest.from_file(APP_PATH, default_timeout=25).run()
    app.switch_page("portals/customer.py").run()
    assert not app.exception
    app.text_input[0].set_value("9876543210")
    app.text_input[1].set_value("Customer@123")
    next(b for b in app.button if "Sign In" in b.label).click().run()
    assert not app.exception
    assert not app.error

    # Verify integrated scanner link right on Home opens Medicine Scanner
    open_scanner_btn = next(b for b in app.button if "Open Full Medicine Scanner" in b.label)
    open_scanner_btn.click().run()
    assert not app.exception
    assert app.session_state["cust_page"] == "Medicine Scanner"

    # Legacy cust_nav redirects cleanly back to Home
    app.session_state["cust_nav"] = "Medicine Search"
    app.run()
    assert not app.exception
    assert app.session_state["cust_page"] == "Home"

    # 1. Enter typo query right on Home screen -> RapidFuzz suggests Paracetamol & lists distinct strengths
    search_box = next(t for t in app.text_input if "Paracetmol" in (t.placeholder or ""))
    search_box.set_value("Paracetmol").run()
    assert not app.exception
    assert "Paracetamol" in " ".join(str(el.value) for el in app.info)

    # 2. Select Paracetamol 500 mg (Tablet) -> shows within-5-km pharmacies strictly ordered nearest first
    med_select = next(sb for sb in app.selectbox if "Select Exact Medicine" in (sb.label or ""))
    assert any("500 mg" in opt for opt in med_select.options)
    assert any("650 mg" in opt for opt in med_select.options)
    opt_500 = next(opt for opt in med_select.options if "500 mg" in opt and "Tablet" in opt)
    med_select.select(opt_500).run()
    assert not app.exception
    _assert_no_raw_html_markdown_leak(app, "Customer:Home5kmOrderedResults")

    success_text = " ".join(str(el.value) for el in app.success)
    assert "10" in success_text
    assert "5 km" in success_text.lower()
    assert "500 mg" in success_text

    # Verify all 10 demo shops appear within 5 km strictly ordered (#1 Sri Lakshmi -> #2 GreenCare -> #3 HealthFirst -> ... -> #10 VitalMed)
    cards_md = " ".join(str(m.value) for m in app.markdown if "mf-med-card" in str(m.value))
    pos_lakshmi = cards_md.find("Sri Lakshmi Jan Aushadhi")
    pos_greencare = cards_md.find("GreenCare Wellness")
    pos_healthfirst = cards_md.find("HealthFirst Community Pharmacy")
    pos_vitalmed = cards_md.find("Bengaluru VitalMed Chemist")
    assert pos_lakshmi != -1 and pos_greencare != -1 and pos_healthfirst != -1 and pos_vitalmed != -1
    assert pos_lakshmi < pos_greencare < pos_healthfirst < pos_vitalmed

    # Switch to a different locality (Whitefield ITPL) -> all 10 demo shops reposition around Whitefield within 5 km
    loc_select = next(sb for sb in app.selectbox if "Your Location" in (sb.label or ""))
    loc_select.select("Whitefield ITPL").run()
    assert not app.exception
    wf_success = " ".join(str(el.value) for el in app.success)
    assert "10" in wf_success and "5 km" in wf_success.lower()
    assert any("Whitefield ITPL" in str(m.value) for m in app.markdown if "mf-med-card" in str(m.value))

    # 3. View Details expands full pharmacy details inline
    details_btn = next(b for b in app.button if "View Details" in b.label)
    details_btn.click().run()
    assert not app.exception
    _assert_no_raw_html_markdown_leak(app, "Customer:HomeViewDetails")
    assert any("Close Details" in b.label for b in app.button)

    # 4. Reserve Medicine navigates to My Reservations pre-filled
    reserve_btn = next(b for b in app.button if "Reserve Medicine" in b.label)
    reserve_btn.click().run()
    assert not app.exception
    assert app.session_state["cust_page"] == "My Reservations"
    assert app.session_state["reserve_pharmacy_id"] is not None
    assert app.session_state["reserve_inventory_id"] is not None

    # 5. Unknown medicine on Home -> clear no-match warning, non-substitution notice, and no leak
    app.session_state["cust_nav"] = "Home"
    app.run()
    search_box = next(t for t in app.text_input if "Paracetmol" in (t.placeholder or ""))
    search_box.set_value("UnknownMedsXYZ").run()
    assert not app.exception
    _assert_no_raw_html_markdown_leak(app, "Customer:HomeNoMatch")
    warn_text = " ".join(str(el.value) for el in app.warning)
    assert "No matching availability found within 5 km" in warn_text

