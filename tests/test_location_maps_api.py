"""Tests for Live GPS consent privacy, Google Maps config/APIs, Geocoding (Area/City/PIN), m/km distance & Directions."""

from pathlib import Path
from types import SimpleNamespace

from streamlit.testing.v1 import AppTest

from backend.admin_api import call_admin_api_inprocess, create_app
from database.db import fetch_all, fetch_one
from database.sample_data import EXTRA_DEMO_SHOP_NAMES, seed_demo_data
from database.schema import init_db
from utils.maps import (
    _decode_google_polyline,
    build_google_directions_url,
    combine_nearby_pharmacies,
    compute_distance_details,
    discover_real_pharmacies_within_radius,
    fetch_route_directions,
    format_distance_label,
    geocode_area_city_or_pin,
    get_user_location_consent,
    save_user_location_consent,
    search_nearby_pharmacies_db,
)

APP_PATH = str(Path(__file__).resolve().parent.parent / "app.py")


def test_01_distance_meters_km_formatting_and_polyline_decoding():
    """Verify distance displays in meters below 1 km and kilometers at >= 1 km, and polyline decodes accurately."""
    assert format_distance_label(0.55) == "550 m"
    assert format_distance_label(0.999) == "999 m"
    assert format_distance_label(1.0) == "1.00 km"
    assert format_distance_label(2.35) == "2.35 km"

    # ~550 m offset north of Bengaluru Central
    d_near = compute_distance_details(12.9716, 77.5946, 12.9765, 77.5946)
    assert 450 <= d_near["distance_meters"] <= 650
    assert d_near["distance_label"].endswith(" m")

    # ~1.8 km offset north
    d_far = compute_distance_details(12.9716, 77.5946, 12.9880, 77.5946)
    assert d_far["distance_meters"] >= 1000
    assert d_far["distance_label"].endswith(" km")

    url = build_google_directions_url(12.9716, 77.5946, 12.9784, 77.6408, travel_mode="driving")
    assert "https://www.google.com/maps/dir/?api=1" in url
    assert "origin=12.971600,77.594600" in url
    assert "destination=12.978400,77.640800" in url

    # Google standard encoded polyline sample: _p~iF~ps|U_ulLnnqC_mqNvxq`@
    pts = _decode_google_polyline("_p~iF~ps|U_ulLnnqC_mqNvxq`@")
    assert len(pts) == 3
    assert abs(pts[0][0] - 38.5) < 0.01 and abs(pts[0][1] - (-120.2)) < 0.01


def test_02_geocode_pin_area_and_google_api_error_handling(tmp_path: Path, monkeypatch):
    """Test local PIN/Area lookup plus mocked Google Geocoding success & error responses."""
    db_file = str(tmp_path / "geo.db")
    init_db(db_file)
    seed_demo_data(db_file)

    ok_bad, msg_bad, _ = geocode_area_city_or_pin("a", db_path=db_file)
    assert not ok_bad and "at least 2 characters" in msg_bad

    ok_pin, _, loc_pin = geocode_area_city_or_pin("560038", db_path=db_file)
    assert ok_pin and loc_pin is not None
    assert loc_pin["pincode"] == "560038"
    assert abs(loc_pin["latitude"] - 12.9784) < 0.01

    ok_city, _, loc_city = geocode_area_city_or_pin("Mysuru", db_path=db_file)
    assert ok_city and loc_city is not None and loc_city["city"] == "Mysuru"

    # Mock Google Geocoding API for an unlisted PIN when GOOGLE_MAPS_API_KEY is set
    monkeypatch.setenv("GOOGLE_MAPS_API_KEY", "test-fake-maps-key")
    monkeypatch.setattr(
        "utils.maps.requests.get",
        lambda url, **kw: SimpleNamespace(
            status_code=200,
            json=lambda: {
                "status": "OK",
                "results": [{"formatted_address": "560095, Koramangala, Bengaluru", "geometry": {"location": {"lat": 12.9279, "lng": 77.6271}}}],
            },
        ),
    )
    ok_gm, msg_gm, loc_gm = geocode_area_city_or_pin("560095", db_path=db_file)
    assert ok_gm and loc_gm is not None and loc_gm["source"] == "Google Geocoding API"
    assert "test-fake-maps-key" not in msg_gm

    # Error handling when Google key is denied — API key never leaked
    monkeypatch.setattr(
        "utils.maps.requests.get",
        lambda url, **kw: SimpleNamespace(
            status_code=200,
            json=lambda: {"status": "REQUEST_DENIED", "error_message": "Key invalid"},
        ),
    )
    ok_err, msg_err, loc_err = geocode_area_city_or_pin("UnknownPlace99999", db_path=db_file)
    assert not ok_err and loc_err is None
    assert "test-fake-maps-key" not in msg_err
    assert "GOOGLE_MAPS_API_KEY" in msg_err


def test_03_directions_api_and_privacy_gps_consent(tmp_path: Path, monkeypatch):
    """Verify Google Directions API decoding/fallback and strict no-storage-without-permission GPS rule."""
    db_file = str(tmp_path / "consent.db")
    monkeypatch.setenv("MEDIFIND_DB_PATH", db_file)
    init_db(db_file)
    seed_demo_data(db_file)

    cust = fetch_one("SELECT user_id FROM Users WHERE role = 'customer' LIMIT 1", db_path=db_file)
    assert cust is not None
    uid = int(cust["user_id"])

    # Permission NOT granted -> MUST refuse and store 0 rows
    ok_denied, msg_denied = save_user_location_consent(
        user_id=uid,
        permission_granted=False,
        latitude=12.9716,
        longitude=77.5946,
        accuracy_meters=12.0,
        db_path=db_file,
    )
    assert not ok_denied and "not granted" in msg_denied.lower()
    assert get_user_location_consent(uid, db_path=db_file) is None

    # Permission explicitly granted -> persists cleanly
    ok_saved, _ = save_user_location_consent(
        user_id=uid,
        permission_granted=True,
        latitude=12.9352,
        longitude=77.6245,
        accuracy_meters=15.0,
        source="gps",
        area_label="Koramangala",
        db_path=db_file,
    )
    assert ok_saved
    saved = get_user_location_consent(uid, db_path=db_file)
    assert saved is not None and abs(saved["latitude"] - 12.9352) < 1e-4

    # Revoking permission immediately removes prior stored coordinates
    ok_revoked, _ = save_user_location_consent(
        user_id=uid,
        permission_granted=False,
        latitude=12.9352,
        longitude=77.6245,
        db_path=db_file,
    )
    assert not ok_revoked
    assert get_user_location_consent(uid, db_path=db_file) is None

    # Mocked Google Directions API route response
    monkeypatch.setenv("GOOGLE_MAPS_API_KEY", "test-dir-key")
    monkeypatch.setattr(
        "utils.maps.requests.get",
        lambda url, **kw: SimpleNamespace(
            status_code=200,
            json=lambda: {
                "status": "OK",
                "routes": [
                    {
                        "overview_polyline": {"points": "_p~iF~ps|U_ulLnnqC_mqNvxq`@"},
                        "legs": [
                            {
                                "distance": {"text": "1.8 km"},
                                "duration": {"text": "6 mins"},
                                "steps": [{"html_instructions": "Turn <b>right</b> onto MG Road", "distance": {"text": "400 m"}}],
                            }
                        ],
                    }
                ],
            },
        ),
    )
    rte = fetch_route_directions(12.9716, 77.5946, 12.9784, 77.6408, travel_mode="driving")
    assert rte["ok"] is True
    assert rte["source"] == "Google Maps Directions API"
    assert rte["duration_text"] == "6 mins"
    assert len(rte["points"]) == 3
    assert rte["steps"] and "Turn right onto MG Road" in rte["steps"][0]


def test_04_location_rest_endpoints_nearby_geocode_directions_and_consent(tmp_path: Path, monkeypatch):
    """Test /api/location/config, /nearby, /geocode, /directions, and /consent-session REST endpoints."""
    db_file = str(tmp_path / "loc_api.db")
    monkeypatch.setenv("MEDIFIND_DB_PATH", db_file)
    monkeypatch.delenv("GOOGLE_MAPS_API_KEY", raising=False)
    init_db(db_file)
    seed_demo_data(db_file)

    app = create_app()

    # 1. Config endpoint never exposes API keys
    c_cfg, _, d_cfg = call_admin_api_inprocess("GET", "/api/location/config", asgi_app=app)
    assert c_cfg == 200
    assert d_cfg["map_provider"] == "openstreetmap_fallback"
    assert d_cfg["required_env_var"] == "GOOGLE_MAPS_API_KEY"

    monkeypatch.setenv("GOOGLE_MAPS_API_KEY", "secret-browser-maps-key")
    c_cfg2, _, d_cfg2 = call_admin_api_inprocess("GET", "/api/location/config", asgi_app=app)
    assert c_cfg2 == 200 and d_cfg2["google_maps_configured"] is True
    assert "secret-browser-maps-key" not in str(d_cfg2)
    monkeypatch.delenv("GOOGLE_MAPS_API_KEY", raising=False)

    # 2. Nearby pharmacies strictly ordered nearest-first (4 core approved shops within 5 km)
    c_near, _, d_near = call_admin_api_inprocess(
        "GET",
        "/api/location/nearby?lat=12.9716&lon=77.5946&radius_km=5&sort_by=nearest",
        asgi_app=app,
    )
    assert c_near == 200 and d_near["count"] == 4
    dists = [p["distance_meters"] for p in d_near["pharmacies"]]
    assert dists == sorted(dists)
    assert d_near["pharmacies"][0]["distance_label"].endswith(" m")
    assert "https://www.google.com/maps/dir/?api=1" in d_near["pharmacies"][0]["google_directions_url"]

    # Invalid coordinates rejected
    c_bad, _, _ = call_admin_api_inprocess("GET", "/api/location/nearby?lat=999&lon=77.59", asgi_app=app)
    assert c_bad == 400

    # 3. Geocode endpoint resolves PIN 560038
    c_geo, _, d_geo = call_admin_api_inprocess("POST", "/api/location/geocode", payload={"query": "560038"}, asgi_app=app)
    assert c_geo == 200 and d_geo["location"]["pincode"] == "560038"

    # 4. Directions endpoint offline fallback
    monkeypatch.setattr("utils.maps.requests.get", lambda *a, **kw: (_ for _ in ()).throw(OSError("offline")))
    c_dir, _, d_dir = call_admin_api_inprocess(
        "POST",
        "/api/location/directions",
        payload={"origin_lat": 12.9716, "origin_lon": 77.5946, "dest_lat": 12.9784, "dest_lon": 77.6408},
        asgi_app=app,
    )
    assert c_dir == 200 and len(d_dir["points"]) >= 2
    assert "google.com/maps/dir" in d_dir["google_maps_url"]

    # 5. Customer JWT + GPS consent enforcement
    c_log, _, d_log = call_admin_api_inprocess(
        "POST",
        "/api/auth/login",
        payload={"mobile": "9876543210", "password": "Customer@123", "role": "customer"},
        asgi_app=app,
    )
    assert c_log == 200
    hdrs = {"Authorization": f"Bearer {d_log['token']}"}

    c_refuse, _, d_refuse = call_admin_api_inprocess(
        "POST",
        "/api/location/consent-session",
        payload={"permission_granted": False, "latitude": 12.9716, "longitude": 77.5946},
        headers=hdrs,
        asgi_app=app,
    )
    assert c_refuse == 403 and d_refuse["stored"] is False

    c_ok, _, d_ok = call_admin_api_inprocess(
        "POST",
        "/api/location/consent-session",
        payload={"permission_granted": True, "latitude": 12.9716, "longitude": 77.5946, "accuracy_meters": 14.0},
        headers=hdrs,
        asgi_app=app,
    )
    assert c_ok == 200 and d_ok["stored"] is True

    c_get, _, d_get = call_admin_api_inprocess("GET", "/api/location/consent-session", headers=hdrs, asgi_app=app)
    assert c_get == 200 and d_get["saved"] is True

    c_del, _, d_del = call_admin_api_inprocess("DELETE", "/api/location/consent-session", headers=hdrs, asgi_app=app)
    assert c_del == 200 and d_del["cleared"] is True


def test_05_customer_home_area_pin_search_filters_and_route_preview(tmp_path: Path, monkeypatch):
    """UI smoke test verifying Area/PIN search, pharmacy filters, and route preview on Customer Home."""
    test_db = str(tmp_path / "cust_loc_ui.db")
    monkeypatch.setenv("MEDIFIND_DB_PATH", test_db)
    init_db(test_db)
    seed_demo_data(test_db)

    at = AppTest.from_file(APP_PATH, default_timeout=25).run()
    at.switch_page("portals/customer.py").run()
    at.text_input[0].set_value("9876543210")
    at.text_input[1].set_value("Customer@123")
    next(b for b in at.button if "Sign In" in b.label).click().run()
    assert not at.exception

    # Area / PIN search centers map on Indiranagar (560038) and discovers nearby Overpass/Google pharmacies strictly <= 5 km
    monkeypatch.setattr(
        "utils.maps.requests.post",
        lambda url, **kw: SimpleNamespace(
            status_code=200,
            json=lambda: {
                "elements": [
                    {
                        "lat": 12.9791,
                        "lon": 77.6415,
                        "tags": {
                            "name": "Indiranagar Live MedShop",
                            "addr:street": "100 Feet Road",
                            "addr:city": "Bengaluru",
                            "addr:postcode": "560038",
                            "phone": "08044556677",
                        },
                    },
                    {
                        "lat": 12.8500,
                        "lon": 77.6600,
                        "tags": {"name": "Far Outside 5km Store"},
                    },
                ]
            },
        ),
    )
    monkeypatch.setattr("utils.maps.requests.get", lambda *a, **kw: (_ for _ in ()).throw(OSError("offline")))
    pin_box = next(t for t in at.text_input if t.key == "home_area_pin_input")
    pin_box.set_value("560038").run()
    next(b for b in at.button if b.key == "home_area_pin_btn").click().run()
    assert not at.exception
    assert at.session_state["home_loc_choice"] == "Searched Area / PIN"
    assert any("560038" in str(el.value) for el in at.success)
    cards_txt = " ".join(str(m.value) for m in at.markdown if "mf-nearest-card" in str(m.value))
    assert "Indiranagar Live MedShop" in cards_txt
    assert "Far Outside 5km Store" not in cards_txt

    # Trigger Show Route on nearest pharmacy in overview list -> Active Route banner renders
    rte_btn = next(b for b in at.button if "Show Route" in (b.label or ""))
    rte_btn.click().run()
    assert not at.exception
    assert at.session_state.get("home_active_route") is not None
    assert any("Active Route" in str(m.value) for m in at.markdown)

    # Clear Route removes banner cleanly
    next(b for b in at.button if b.key == "home_clear_route_btn").click().run()
    assert not at.exception
    assert at.session_state.get("home_active_route") is None


def test_06_extra_demo_shops_removed_and_live_gps_5km_discovery(tmp_path: Path, monkeypatch):
    """Verify extra 6 demo shops removed, strict <=5 km GPS enforcement, and real OSM/Google Places 5 km discovery."""
    db_file = str(tmp_path / "gps_5km_disc.db")
    monkeypatch.setenv("MEDIFIND_DB_PATH", db_file)
    monkeypatch.delenv("GOOGLE_MAPS_API_KEY", raising=False)
    init_db(db_file)
    seed_demo_data(db_file)

    all_phs = fetch_all("SELECT name, status, is_demo_data FROM Pharmacies", db_path=db_file)
    names = {p["name"] for p in all_phs}
    for extra in EXTRA_DEMO_SHOP_NAMES:
        assert extra not in names
    approved_demo = [p for p in all_phs if p["status"] == "Approved" and p["is_demo_data"] == 1]
    assert len(approved_demo) == 4

    # GPS in Hassan (13.0068, 76.0996): Bengaluru DB shops (>150 km away) MUST NOT appear within 5 km
    hassan_db = search_nearby_pharmacies_db(13.0068, 76.0996, radius_km=5.0, db_path=db_file)
    assert hassan_db == []

    # 1. Mocked Nominatim OSM bounded search within 5 km (strictly excludes > 5 km shops)
    monkeypatch.setattr(
        "utils.maps.requests.get",
        lambda url, **kw: SimpleNamespace(
            status_code=200,
            json=lambda: [
                {
                    "name": "Hassan Central Chemists",
                    "lat": "13.0082",
                    "lon": "76.1008",
                    "address": {"road": "BM Road", "city": "Hassan", "postcode": "573201"},
                    "extratags": {"phone": "08172260001"},
                },
                {
                    "name": "Outskirts > 5 km",
                    "lat": "13.0850",
                    "lon": "76.1000",
                    "address": {"city": "Hassan"},
                    "extratags": {},
                },
            ],
        ),
    )
    disc_nom = discover_real_pharmacies_within_radius(13.0068, 76.0996, radius_km=5.0, use_cache=False)
    assert disc_nom["source"] == "OpenStreetMap Live Discovery"
    assert [p["name"] for p in disc_nom["pharmacies"]] == ["Hassan Central Chemists"]

    # 2. When Nominatim is unavailable, Overpass fallback returns local pharmacies strictly <= 5 km
    monkeypatch.setattr("utils.maps.requests.get", lambda *a, **kw: (_ for _ in ()).throw(OSError("offline")))
    monkeypatch.setattr(
        "utils.maps.requests.post",
        lambda url, **kw: SimpleNamespace(
            status_code=200,
            json=lambda: {
                "elements": [
                    {
                        "lat": 13.0080,
                        "lon": 76.1010,
                        "tags": {"name": "Hassan Apollo Wellness", "addr:street": "BM Road", "addr:postcode": "573201", "phone": "08172260000"},
                    },
                    {
                        "lat": 13.0800,
                        "lon": 76.1000,
                        "tags": {"name": "Too Far Highway Store (>8 km)"},
                    },
                ]
            },
        ),
    )
    disc_osm = discover_real_pharmacies_within_radius(13.0068, 76.0996, radius_km=5.0, use_cache=False)
    assert disc_osm["source"] == "OpenStreetMap Live Discovery"
    assert len(disc_osm["pharmacies"]) == 1
    assert disc_osm["pharmacies"][0]["name"] == "Hassan Apollo Wellness"
    assert disc_osm["pharmacies"][0]["distance_meters"] < 1000
    assert disc_osm["pharmacies"][0]["distance_label"].endswith(" m")

    merged = combine_nearby_pharmacies(hassan_db, disc_osm["pharmacies"], radius_km=5.0)
    assert len(merged) == 1 and merged[0]["name"] == "Hassan Apollo Wellness"

    # Google Places Nearby Search within 5 km when GOOGLE_MAPS_API_KEY is configured
    monkeypatch.setenv("GOOGLE_MAPS_API_KEY", "test-places-key")
    monkeypatch.setattr(
        "utils.maps.requests.get",
        lambda url, **kw: SimpleNamespace(
            status_code=200,
            json=lambda: {
                "status": "OK",
                "results": [
                    {
                        "name": "Sri Chamundi Medicals",
                        "vicinity": "BM Road, Hassan 573201",
                        "geometry": {"location": {"lat": 13.0120, "lng": 76.1030}},
                    },
                    {
                        "name": "Beyond 5km Pharmacy",
                        "vicinity": "Outskirts",
                        "geometry": {"location": {"lat": 13.0900, "lng": 76.1030}},
                    },
                ],
            },
        ),
    )
    disc_gm = discover_real_pharmacies_within_radius(13.0068, 76.0996, radius_km=5.0, use_cache=False)
    assert disc_gm["source"] == "Google Places API"
    assert [p["name"] for p in disc_gm["pharmacies"]] == ["Sri Chamundi Medicals"]

    # Backend REST /api/location/nearby?lat=13.0068&lon=76.0996&radius_km=5&discover=1 returns only 5 km stores
    app = create_app()
    c_h, _, d_h = call_admin_api_inprocess(
        "GET",
        "/api/location/nearby?lat=13.0068&lon=76.0996&radius_km=5&discover=1",
        asgi_app=app,
    )
    assert c_h == 200
    assert d_h["count"] == 1
    assert d_h["pharmacies"][0]["name"] == "Sri Chamundi Medicals"
