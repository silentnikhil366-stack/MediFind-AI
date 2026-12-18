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
    assert len(at_cust.tabs) == 0
    assert any("Don't have an account?" in str(c.value) for c in at_cust.caption)
    next(b for b in at_cust.button if b.key == "cust_goto_register_btn" and b.label == "Register as Customer →").click().run()
    assert not at_cust.exception
    assert at_cust.session_state["customer_auth_view"] == "register"
    assert any("Create Your Customer Account" in str(m.value) for m in at_cust.markdown)
    next(b for b in at_cust.button if b.key == "cust_reg_to_login_btn").click().run()
    assert not at_cust.exception
    assert at_cust.session_state["customer_auth_view"] == "login"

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
    assert len(at_own.tabs) == 0
    assert any("Don't have a pharmacy account?" in str(c.value) for c in at_own.caption)
    next(b for b in at_own.button if b.key == "owner_goto_register_btn" and b.label == "Register Your Pharmacy →").click().run()
    assert not at_own.exception
    assert at_own.session_state["owner_auth_view"] == "register"
    assert any("Create Your Pharmacy Owner Account" in str(m.value) for m in at_own.markdown)
    next(b for b in at_own.button if b.key == "owner_reg_to_login_btn").click().run()
    assert not at_own.exception
    assert at_own.session_state["owner_auth_view"] == "login"

    at_own.text_input[0].set_value("9123456780")
    at_own.text_input[1].set_value("Owner@123")
    at_own.button[0].click().run()
    assert not at_own.exception
    assert at_own.session_state["auth_user"]["role"] == "pharmacy_owner"
    assert bool(at_own.session_state["pharmacy_jwt"])

    owner_sb_labels = [b.label for b in at_own.sidebar.button]
    assert not any(
        rem in lbl for lbl in owner_sb_labels
        for rem in ("Suppliers & Purchases", "Record Sales", "Low Stock Alerts")
    )

    for page in [
        "Dashboard",
        "Medicine Management",
        "Inventory Management",
        "Reservations",
        "AI Stock Prediction",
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

    # 4. Admin Portal (/admin): OTP removed — Name + Email + +91 Phone + Password Login, Register & Forgot Password nav -> all admin pages + logout
    monkeypatch.setenv("ADMIN_API_BASE_URL", "http://127.0.0.1:59999")
    monkeypatch.setenv("ADMIN_JWT_SECRET", "ui_test_jwt_secret_key_987654")

    at_adm = AppTest.from_file(APP_PATH, default_timeout=25)
    at_adm.run()
    at_adm.switch_page("portals/admin.py").run()
    assert not at_adm.exception
    _assert_no_raw_html_markdown_leak(at_adm, "Admin Login")

    # Verify OTP buttons/inputs are removed from Admin Portal
    assert not any("OTP" in (b.label or "") for b in at_adm.button)
    assert not any("OTP" in (t.label or "") for t in at_adm.text_input)

    # Verify Register as Admin link -> Registration view (takes Name, Email, Phone; no OTP and no Invitation Code) -> Back to Sign In link
    next(b for b in at_adm.button if b.key == "adm_goto_register_btn").click().run()
    assert not at_adm.exception
    _assert_no_raw_html_markdown_leak(at_adm, "Admin Register")
    assert at_adm.session_state["admin_auth_view"] == "register"
    assert not any("OTP" in (b.label or "") for b in at_adm.button)
    assert not any(t.key == "adm_reg_invite_code" or "Invitation" in (t.label or "") for t in at_adm.text_input)
    assert not any(t.key == "adm_reg_code" or "Admin ID" in (t.label or "") for t in at_adm.text_input)
    assert any(t.key == "adm_reg_name" for t in at_adm.text_input)
    assert any(t.key == "adm_reg_email" for t in at_adm.text_input)
    assert any(t.key == "adm_reg_phone" for t in at_adm.text_input)

    next(b for b in at_adm.button if b.key == "adm_reg_to_login_btn").click().run()
    assert not at_adm.exception
    assert at_adm.session_state["admin_auth_view"] == "login"

    # Reject invalid Admin login credentials cleanly
    next(t for t in at_adm.text_input if t.key == "adm_login_name").set_value("MediFind Platform Admin")
    next(t for t in at_adm.text_input if t.key == "adm_login_email").set_value("admin@medifind.ai")
    next(t for t in at_adm.text_input if t.key == "adm_login_phone").set_value("9000000001")
    next(t for t in at_adm.text_input if t.key == "adm_login_pw").set_value("WrongPass@999")
    next(b for b in at_adm.button if b.key == "adm_final_login_btn").click().run()
    assert not at_adm.exception
    assert any("Invalid" in str(el.value) for el in at_adm.error)

    # Direct Admin Sign In via Full Name + Email + Phone + Password (no OTP)
    next(t for t in at_adm.text_input if t.key == "adm_login_name").set_value("MediFind Platform Admin")
    next(t for t in at_adm.text_input if t.key == "adm_login_email").set_value("admin@medifind.ai")
    next(t for t in at_adm.text_input if t.key == "adm_login_phone").set_value("+91 9000000001")
    next(t for t in at_adm.text_input if t.key == "adm_login_pw").set_value("Admin@123")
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
        if page == "Settings":
            assert not any("Invitation" in (b.label or "") for b in at_adm.button)
            for df_el in at_adm.dataframe:
                assert "ID" not in list(df_el.value.columns)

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
    assert "4" in success_text
    assert "5 km" in success_text.lower()
    assert "500 mg" in success_text

    # Verify the 4 core demo shops appear within 5 km strictly ordered (#1 Sri Lakshmi -> #2 GreenCare -> #3 HealthFirst -> #4 Namma)
    cards_md = " ".join(str(m.value) for m in app.markdown if "mf-med-card" in str(m.value))
    pos_lakshmi = cards_md.find("Sri Lakshmi Jan Aushadhi")
    pos_greencare = cards_md.find("GreenCare Wellness")
    pos_healthfirst = cards_md.find("HealthFirst Community Pharmacy")
    pos_namma = cards_md.find("Namma Bengaluru Medicos")
    assert pos_lakshmi != -1 and pos_greencare != -1 and pos_healthfirst != -1 and pos_namma != -1
    assert pos_lakshmi < pos_greencare < pos_healthfirst < pos_namma
    assert "Bengaluru VitalMed Chemist" not in cards_md

    # Switch to a different locality (Whitefield ITPL) -> all 4 core demo shops reposition around Whitefield within 5 km
    loc_select = next(sb for sb in app.selectbox if "Your Location" in (sb.label or ""))
    loc_select.select("Whitefield ITPL").run()
    assert not app.exception
    wf_success = " ".join(str(el.value) for el in app.success)
    assert "4" in wf_success and "5 km" in wf_success.lower()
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


def test_pharmacy_medicine_management_saved_table_and_edit_sync(tmp_path: Path, monkeypatch):
    """Saving multiple medicines shows them in Saved Medicines Table and syncs the same copy into Edit section."""
    test_db = str(tmp_path / "med_mgmt_sync.db")
    monkeypatch.setenv("MEDIFIND_DB_PATH", test_db)
    init_db(test_db)
    seed_demo_data(test_db)

    at = AppTest.from_file(APP_PATH, default_timeout=20)
    at.run()
    at.switch_page("portals/pharmacy.py").run()
    assert not at.exception

    at.text_input[0].set_value("9123456780")
    at.text_input[1].set_value("Owner@123")
    at.button[0].click().run()
    assert not at.exception
    assert at.session_state["auth_user"]["role"] == "pharmacy_owner"

    at.session_state["owner_nav"] = "Medicine Management"
    at.run()
    assert not at.exception
    _assert_no_raw_html_markdown_leak(at, "Owner:MedMgmtInitial")

    # 1. Select first preset medicine (Dolo 650) and click Save -> appears in Add & Edit Saved table copies
    preset_sel = next(sb for sb in at.selectbox if "Quick-Select Real Medicine" in (sb.label or ""))
    dolo_opt = next(opt for opt in preset_sel.options if opt.startswith("Dolo 650"))
    preset_sel.select(dolo_opt).run()
    save_btn = next(b for b in at.button if "Save Medicine to Database" in b.label)
    save_btn.click().run()
    assert not at.exception
    assert any("Dolo 650" in str(el.value) for el in at.success)

    saved_tables = [df for df in at.dataframe if "Medicine Name" in list(df.value.columns) and len(df.value) == 1]
    assert len(saved_tables) == 2
    assert list(saved_tables[0].value["Medicine Name"]) == ["Dolo 650"]
    assert list(saved_tables[1].value["Medicine Name"]) == ["Dolo 650"]

    # 2. Select second preset medicine (Azithral 500) and click Save -> both accumulate in both copies
    preset_sel = next(sb for sb in at.selectbox if "Quick-Select Real Medicine" in (sb.label or ""))
    azee_opt = next(opt for opt in preset_sel.options if opt.startswith("Azithral 500"))
    preset_sel.select(azee_opt).run()
    save_btn = next(b for b in at.button if "Save Medicine to Database" in b.label)
    save_btn.click().run()
    assert not at.exception

    saved_tables = [df for df in at.dataframe if "Medicine Name" in list(df.value.columns) and len(df.value) == 2]
    assert len(saved_tables) == 2
    assert set(saved_tables[0].value["Medicine Name"]) == {"Dolo 650", "Azithral 500"}
    assert list(saved_tables[0].value["Medicine Name"]) == list(saved_tables[1].value["Medicine Name"])

    # 3. Enter Custom medicine (Ketorol DT) and click Save -> all 3 persist and match in Add & Edit copies
    preset_sel = next(sb for sb in at.selectbox if "Quick-Select Real Medicine" in (sb.label or ""))
    preset_sel.select("Custom Medicine (Enter Manually)").run()
    med_in = next(t for t in at.text_input if "1. Medicine Name" in (t.label or ""))
    price_in = next(n for n in at.number_input if "2. Price per Pack" in (n.label or ""))
    qty_in = next(n for n in at.number_input if "3. Quantity" in (n.label or ""))
    min_in = next(n for n in at.number_input if "4. Minimum Stock Level" in (n.label or ""))
    med_in.set_value("Ketorol DT")
    price_in.set_value(58.0)
    qty_in.set_value(45)
    min_in.set_value(12)
    save_btn = next(b for b in at.button if "Save Medicine to Database" in b.label)
    save_btn.click().run()
    assert not at.exception

    saved_tables = [df for df in at.dataframe if "Medicine Name" in list(df.value.columns) and len(df.value) == 3]
    assert len(saved_tables) == 2
    assert saved_tables[0].value.iloc[0]["Medicine Name"] == "Ketorol DT"
    assert list(saved_tables[0].value["Medicine Name"]) == list(saved_tables[1].value["Medicine Name"])

    # 4. Edit Ketorol DT in Edit section -> updates Price & Qty across both copies
    ed_price = next(n for n in at.number_input if n.label == "2. Price per Pack (₹)")
    ed_qty = next(n for n in at.number_input if n.label == "3. Quantity")
    ed_price.set_value(64.0)
    ed_qty.set_value(90)
    upd_btn = next(b for b in at.button if "Save Changes to Database" in b.label)
    upd_btn.click().run()
    assert not at.exception
    assert any("updated cleanly" in str(el.value) for el in at.success)

    saved_tables = [df for df in at.dataframe if "Medicine Name" in list(df.value.columns) and len(df.value) == 3]
    assert len(saved_tables) == 2
    row0_add = saved_tables[0].value.iloc[0]
    row0_edit = saved_tables[1].value.iloc[0]
    assert int(row0_add["Quantity"]) == 90 and int(row0_edit["Quantity"]) == 90
    assert "64.00" in str(row0_add["Price per Pack (₹)"]) and "64.00" in str(row0_edit["Price per Pack (₹)"])


def test_pharmacy_inventory_ml_alerts_sorting_and_no_expiry(tmp_path: Path, monkeypatch):
    """Inventory Management pulls Medicine Management items, runs AI/ML Low/Out alerts, keeps alerts on top in both Increasing/Decreasing sort, omits Adjust/List widgets & Expiry, and auto-detects Medicine Management qty edits."""
    from database.db import fetch_one
    from pharmacy.inventory import add_or_update_inventory_item

    test_db = str(tmp_path / "inv_ml_ctrl.db")
    monkeypatch.setenv("MEDIFIND_DB_PATH", test_db)
    init_db(test_db)
    seed_demo_data(test_db)

    owner = fetch_one("SELECT * FROM Users WHERE mobile = ? AND role = 'pharmacy_owner'", ("9123456780",), test_db)
    ph = fetch_one(
        "SELECT * FROM Pharmacies WHERE owner_id = ? ORDER BY created_at DESC, pharmacy_id DESC LIMIT 1",
        (owner["user_id"],),
        test_db,
    )
    assert owner and ph

    # Store 4 medicines in Medicine Management: 1 Out of Stock (0), 1 Low Stock (6), 2 In Stock (40, 120)
    add_or_update_inventory_item(owner["user_id"], owner["full_name"], ph["pharmacy_id"], "EmptyMed Zero", "500 mg", "Tablet", "Lab", "B1", "2028-01-01", 0, 40.0, 15, db_path=test_db)
    add_or_update_inventory_item(owner["user_id"], owner["full_name"], ph["pharmacy_id"], "LowMed Few", "10 mg", "Tablet", "Lab", "B2", "2028-01-01", 6, 30.0, 15, db_path=test_db)
    add_or_update_inventory_item(owner["user_id"], owner["full_name"], ph["pharmacy_id"], "MidStock Med", "250 mg", "Capsule", "Lab", "B3", "2028-01-01", 40, 50.0, 10, db_path=test_db)
    add_or_update_inventory_item(owner["user_id"], owner["full_name"], ph["pharmacy_id"], "HighStock Med", "100 mg", "Syrup", "Lab", "B4", "2028-01-01", 120, 80.0, 10, db_path=test_db)

    at = AppTest.from_file(APP_PATH, default_timeout=20)
    at.run()
    at.switch_page("portals/pharmacy.py").run()
    at.text_input[0].set_value("9123456780")
    at.text_input[1].set_value("Owner@123")
    at.button[0].click().run()

    at.session_state["owner_nav"] = "Inventory Management"
    at.run()
    assert not at.exception
    _assert_no_raw_html_markdown_leak(at, "Owner:InvML")

    # Verify removed widgets are absent
    assert not any("Select Medicine to Adjust Stock" in (sb.label or "") for sb in at.selectbox)
    assert not any("Step Qty" in (ni.label or "") for ni in at.number_input)
    assert not any("Set 0 Stock" in (b.label or "") for b in at.button)
    assert not any("AI / ML Low Stock List" in str(sh.value or "") for sh in at.subheader)
    assert not any("AI / ML Out of Stock List" in str(sh.value or "") for sh in at.subheader)

    # Verify Owner Alert banners fired for Out-of-Stock & Low-Stock
    err_txt = " ".join(str(el.value) for el in at.error)
    warn_txt = " ".join(str(el.value) for el in at.warning)
    assert "OWNER OUT-OF-STOCK ALERT" in err_txt and "EmptyMed Zero" in err_txt
    assert "OWNER LOW-STOCK AI/ML ALERT" in warn_txt and "LowMed Few" in warn_txt

    # Verify main Stock Control table has NO Expiry column and alerts are on top (Increasing order: 0, 6, 40, 120)
    main_df = next(df.value for df in at.dataframe if "Stock Status" in list(df.value.columns))
    assert not any("expir" in str(c).lower() for c in main_df.columns)
    assert list(main_df["Medicine Name"]) == ["EmptyMed Zero", "LowMed Few", "MidStock Med", "HighStock Med"]

    # Switch to Decreasing order -> Low/Out alerts STILL stay pinned on top, healthy items descend (120 -> 40)
    sort_sel = next(sb for sb in at.selectbox if "Sort Order" in (sb.label or ""))
    dec_opt = next(opt for opt in sort_sel.options if opt.startswith("Decreasing"))
    sort_sel.select(dec_opt).run()
    assert not at.exception

    main_df_dec = next(df.value for df in at.dataframe if "Stock Status" in list(df.value.columns))
    dec_names = list(main_df_dec["Medicine Name"])
    assert set(dec_names[:2]) == {"LowMed Few", "EmptyMed Zero"}
    assert dec_names[2:] == ["HighStock Med", "MidStock Med"]

    # Connect from Medicine Management: edit MidStock Med quantity to 0 -> AI detects Out of Stock & puts it on top in Inventory Management
    at.session_state["owner_nav"] = "Medicine Management"
    at.run()
    ed_sel = next(sb for sb in at.selectbox if "Select Medicine to Edit or Delete" in (sb.label or ""))
    mid_opt = next(opt for opt in ed_sel.options if "MidStock Med" in opt)
    ed_sel.select(mid_opt).run()
    ed_qty = next(n for n in at.number_input if n.label == "3. Quantity")
    ed_qty.set_value(0)
    upd_btn = next(b for b in at.button if "Save Changes to Database" in b.label)
    upd_btn.click().run()
    assert not at.exception
    assert any("OUT OF STOCK" in str(el.value) for el in at.error)

    at.session_state["owner_nav"] = "Inventory Management"
    at.run()
    assert not at.exception
    err_after = " ".join(str(el.value) for el in at.error)
    assert "MidStock Med" in err_after
    main_df_after = next(df.value for df in at.dataframe if "Stock Status" in list(df.value.columns))
    top3_names = list(main_df_after["Medicine Name"][:3])
    assert set(top3_names) == {"EmptyMed Zero", "LowMed Few", "MidStock Med"}
    assert list(main_df_after["Medicine Name"])[3] == "HighStock Med"

    # Stock History Ledger must NOT contain Reference, Actor, or Time columns
    hist_df = next(df.value for df in at.dataframe if "Action" in list(df.value.columns) and "Before" in list(df.value.columns))
    assert not any(col in list(hist_df.columns) for col in ("Reference", "Actor", "Time"))

    # Import caption text removed
    assert not any("Import multiple medicines from" in str(m.value or "") for m in at.markdown)

    # Calculate & Import medicine list saves directly into Medicine Management
    import pandas as pd
    from pharmacy.inventory import calculate_and_import_medicine_list, get_saved_pharmacy_medicines

    upload_df = pd.DataFrame([
        {"Medicine Name": "BulkCal D3", "Price per Pack (₹)": "₹120.00", "Quantity": 5, "Minimum Stock": 15},
        {"Medicine Name": "BulkCefix 200", "Price per Pack (₹)": "₹95.00", "Quantity": 40, "Minimum Stock": 10},
    ])
    imp_cnt, imp_errs, saved_rows, summary = calculate_and_import_medicine_list(
        owner["user_id"], owner["full_name"], ph["pharmacy_id"], upload_df, db_path=test_db
    )
    assert imp_cnt == 2 and imp_errs == []
    assert summary["total_units"] == 45
    assert summary["total_value"] == 4400.0
    assert summary["low_stock_count"] == 1 and summary["out_of_stock_count"] == 0
    saved_med_names = {r["medicine_name"] for r in get_saved_pharmacy_medicines(ph["pharmacy_id"], db_path=test_db)}
    assert {"BulkCal D3", "BulkCefix 200"}.issubset(saved_med_names)


def test_reservation_half_deposit_owner_number_timing_and_auto_cancel(tmp_path: Path, monkeypatch):
    """Reservation stores 50% advance, owner number, pickup timing, displays terms to user & owner, and auto-cancels with non-return after missed pickup time."""
    from datetime import datetime, timedelta
    from customer.reservations import create_reservation, get_customer_reservations
    from database.db import execute_query, fetch_one
    from pharmacy.reservations import get_owner_reservations, update_owner_reservation_status

    test_db = str(tmp_path / "res_policy.db")
    monkeypatch.setenv("MEDIFIND_DB_PATH", test_db)
    init_db(test_db)
    seed_demo_data(test_db)

    cust = fetch_one("SELECT * FROM Users WHERE mobile = ? AND role = 'customer'", ("9876543210",), test_db)
    owner = fetch_one("SELECT * FROM Users WHERE mobile = ? AND role = 'pharmacy_owner'", ("9123456780",), test_db)
    ph = fetch_one(
        "SELECT * FROM Pharmacies WHERE owner_id = ? ORDER BY created_at DESC, pharmacy_id DESC LIMIT 1",
        (owner["user_id"],),
        test_db,
    )
    inv = fetch_one("SELECT * FROM Inventory WHERE pharmacy_id = ? AND quantity >= 10 LIMIT 1", (ph["pharmacy_id"],), test_db)
    start_qty = int(inv["quantity"])
    future_tm = (datetime.now() + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M")

    ok, msg, rid = create_reservation(
        customer_id=cust["user_id"],
        pharmacy_id=ph["pharmacy_id"],
        inventory_id=inv["inventory_id"],
        quantity=2,
        prepayment_mode="Demo Prepaid",
        pickup_time=future_tm,
        db_path=test_db,
    )
    assert ok and rid is not None
    assert owner["mobile"] in msg

    res_row = fetch_one("SELECT * FROM Reservations WHERE reservation_id = ?", (rid,), test_db)
    expected_total = round(float(inv["price"]) * 2, 2)
    expected_half = round(expected_total * 0.5, 2)
    assert float(res_row["total_amount"]) == expected_total
    assert float(res_row["deposit_paid"]) == expected_half
    assert res_row["owner_payment_number"] == owner["mobile"]
    assert res_row["pickup_time"] == future_tm

    # Owner accepts (holds stock)
    ok_acc, _ = update_owner_reservation_status(owner["user_id"], owner["full_name"], rid, "Accepted", db_path=test_db)
    assert ok_acc
    assert int(fetch_one("SELECT quantity FROM Inventory WHERE inventory_id = ?", (inv["inventory_id"],), test_db)["quantity"]) == start_qty - 2

    # UI check on both Customer & Owner reservation portals shows Medicine Name, Qty, Price, Half Paid, Owner No., Pickup Timing, and Condition
    at_c = AppTest.from_file(APP_PATH, default_timeout=20)
    at_c.run()
    at_c.switch_page("portals/customer.py").run()
    at_c.text_input[0].set_value("9876543210")
    at_c.text_input[1].set_value("Customer@123")
    at_c.button[0].click().run()
    at_c.session_state["cust_nav"] = "My Reservations"
    at_c.run()
    assert not at_c.exception
    c_md = " ".join(str(m.value) for m in at_c.markdown) + " " + " ".join(str(w.value) for w in at_c.warning)
    assert "not returned" in c_md.lower() or "non-refundable" in c_md.lower()
    c_df = next(df.value for df in at_c.dataframe if "Pickup Timing" in list(df.value.columns))
    assert {"Medicine Name", "Qty", "Price", "Half Paid (50%)", "Owner No.", "Pickup Timing", "Status"}.issubset(set(c_df.columns))

    at_o = AppTest.from_file(APP_PATH, default_timeout=20)
    at_o.run()
    at_o.switch_page("portals/pharmacy.py").run()
    at_o.text_input[0].set_value("9123456780")
    at_o.text_input[1].set_value("Owner@123")
    at_o.button[0].click().run()
    at_o.session_state["owner_nav"] = "Reservations"
    at_o.run()
    assert not at_o.exception
    o_md = " ".join(str(m.value) for m in at_o.markdown) + " " + " ".join(str(w.value) for w in at_o.warning)
    assert owner["mobile"] in o_md and "not returned" in o_md.lower()
    o_df = next(df.value for df in at_o.dataframe if "Pickup Timing" in list(df.value.columns))
    assert {"Medicine Name", "Qty", "Price", "Half Paid (50%)", "Owner No.", "Pickup Timing", "Status"}.issubset(set(o_df.columns))

    # Simulate missed pickup time (pickup_time in the past) -> cannot complete, auto-cancels, stock restored, deposit stays paid (not returned)
    past_tm = (datetime.now() - timedelta(minutes=30)).strftime("%Y-%m-%d %H:%M")
    execute_query("UPDATE Reservations SET pickup_time = ? WHERE reservation_id = ?", (past_tm, rid), test_db)

    ok_late, late_msg = update_owner_reservation_status(owner["user_id"], owner["full_name"], rid, "Completed", db_path=test_db)
    assert not ok_late and "cancelled" in late_msg.lower() and "not returned" in late_msg.lower()

    cust_rows = get_customer_reservations(cust["user_id"], db_path=test_db)
    own_rows = get_owner_reservations(ph["pharmacy_id"], db_path=test_db)
    assert cust_rows[0]["status"] == "Cancelled"
    assert own_rows[0]["status"] == "Cancelled"
    assert float(cust_rows[0]["deposit_paid"]) == expected_half
    assert int(fetch_one("SELECT quantity FROM Inventory WHERE inventory_id = ?", (inv["inventory_id"],), test_db)["quantity"]) == start_qty


def test_pharmacy_dashboard_connected_reports_and_navigation(tmp_path: Path, monkeypatch):
    """Pharmacy Dashboard displays Connected Reports live summary across all modules, multi-sheet workbook export, and working navigation links."""
    test_db = str(tmp_path / "dash_reports.db")
    monkeypatch.setenv("MEDIFIND_DB_PATH", test_db)
    init_db(test_db)
    seed_demo_data(test_db)

    at = AppTest.from_file(APP_PATH, default_timeout=25)
    at.run()
    at.switch_page("portals/pharmacy.py").run()
    at.text_input[0].set_value("9123456780")
    at.text_input[1].set_value("Owner@123")
    at.button[0].click().run()
    assert not at.exception
    _assert_no_raw_html_markdown_leak(at, "Owner:DashboardReports")

    # Executive Summary table contains all 6 connected reports
    summary_df = next(df.value for df in at.dataframe if "Report" in list(df.value.columns))
    reports_list = list(summary_df["Report"])
    assert any("Medicine Management" in r for r in reports_list)
    assert any("Inventory & AI Stock Control" in r for r in reports_list)
    assert any("Stock History Ledger" in r for r in reports_list)
    assert any("Customer Reservations & Deposits" in r for r in reports_list)
    assert any("AI Stock-Out Prediction" in r for r in reports_list)
    assert any("Sales Analytics & Revenue" in r for r in reports_list)

    # Verify clickable report link navigates straight to Sales Analytics cleanly
    sales_btn = next(b for b in at.button if b.key == "dash_link_sales")
    sales_btn.click().run()
    assert not at.exception
    assert at.session_state["owner_page"] == "Sales Analytics"

    # Back to Dashboard -> click Reservations link
    at.session_state["owner_nav"] = "Dashboard"
    at.run()
    res_btn = next(b for b in at.button if b.key == "dash_link_res")
    res_btn.click().run()
    assert not at.exception
    assert at.session_state["owner_page"] == "Reservations"

    # Back to Dashboard -> click Inventory link
    at.session_state["owner_nav"] = "Dashboard"
    at.run()
    inv_btn = next(b for b in at.button if b.key == "dash_link_inv")
    inv_btn.click().run()
    assert not at.exception
    assert at.session_state["owner_page"] == "Inventory Management"


def test_admin_direct_auth_register_login_and_forgot_password_api(tmp_path: Path, monkeypatch):
    """Verify OTP-free Admin direct Login, Register & Forgot Password using Name, Email ID, and +91 Phone Number."""
    from backend.admin_api import call_admin_api_inprocess, create_app

    db_file = str(tmp_path / "admin_direct.db")
    monkeypatch.setenv("MEDIFIND_DB_PATH", db_file)
    monkeypatch.setenv("ADMIN_JWT_SECRET", "direct_auth_test_jwt_secret_123456")
    monkeypatch.setenv("ADMIN_SETUP_KEY", "SUPER-DIRECT-2026")
    app = create_app()

    # 1. Default Super-Admin login via Name + Email + +91 Phone + Password (no OTP)
    c_log, _, d_log = call_admin_api_inprocess(
        "POST",
        "/api/admin/login/direct",
        payload={
            "full_name": "MediFind Platform Admin",
            "email": "admin@medifind.ai",
            "phone": "+91 9000000001",
            "password": "Admin@123",
        },
        asgi_app=app,
    )
    assert c_log == 200 and d_log.get("token")

    # Wrong name rejected even if email, phone, and password match
    c_bad_name, _, _ = call_admin_api_inprocess(
        "POST",
        "/api/admin/login/direct",
        payload={
            "full_name": "Wrong Person Name",
            "email": "admin@medifind.ai",
            "phone": "9000000001",
            "password": "Admin@123",
        },
        asgi_app=app,
    )
    assert c_bad_name == 401

    # 2. Register Admin directly with Name, Email, Phone (no invitation code, Pending Approval -> Super-Admin approves)
    c_reg, _, d_reg = call_admin_api_inprocess(
        "POST",
        "/api/admin/register/direct",
        payload={
            "full_name": "Ananya Deshmukh",
            "email": "ananya.admin@medifind.ai",
            "phone": "9888777666",
            "password": "Ananya@2026",
            "confirm_password": "Ananya@2026",
        },
        asgi_app=app,
    )
    assert c_reg == 201 and d_reg["approval_status"] == "Pending Approval"

    c_app, _, d_app = call_admin_api_inprocess(
        "POST",
        "/api/admin/pending-approvals/decide",
        headers={"Authorization": f"Bearer {d_log['token']}"},
        payload={"admin_id": d_reg["admin"]["admin_id"], "decision": "Approved"},
        asgi_app=app,
    )
    assert c_app == 200, d_app

    # 3. Direct Forgot Password via Name + Email + Phone -> updates password -> old password fails -> new password works
    c_fp, _, _ = call_admin_api_inprocess(
        "POST",
        "/api/admin/forgot-password/direct",
        payload={
            "full_name": "Ananya Deshmukh",
            "email": "ananya.admin@medifind.ai",
            "phone": "+91 9888777666",
            "new_password": "AnanyaNew#2026",
            "confirm_password": "AnanyaNew#2026",
        },
        asgi_app=app,
    )
    assert c_fp == 200

    c_old_fail, _, _ = call_admin_api_inprocess(
        "POST",
        "/api/admin/login/direct",
        payload={
            "full_name": "Ananya Deshmukh",
            "email": "ananya.admin@medifind.ai",
            "phone": "9888777666",
            "password": "Ananya@2026",
        },
        asgi_app=app,
    )
    assert c_old_fail == 401

    c_new_ok, _, d_new_ok = call_admin_api_inprocess(
        "POST",
        "/api/admin/login/direct",
        payload={
            "full_name": "Ananya Deshmukh",
            "email": "ananya.admin@medifind.ai",
            "phone": "9888777666",
            "password": "AnanyaNew#2026",
        },
        asgi_app=app,
    )
    assert c_new_ok == 200 and d_new_ok.get("token")





