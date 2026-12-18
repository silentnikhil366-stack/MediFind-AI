"""Google Maps, OpenStreetMap, Geopy distance (m/km), Geocoding, Directions & GPS Consent helpers."""

import math
from pathlib import Path
import re
import time
from typing import Any, Iterable, Optional, Tuple

import folium
from geopy.distance import geodesic
import requests

from database.db import fetch_all, fetch_one, transaction
from utils.config import get_google_maps_api_key
from utils.validators import validate_coordinates

BENGALURU_LOCATIONS: dict[str, Tuple[float, float]] = {
    "Majestic / Kempegowda Bus Stand (Central)": (12.9767, 77.5713),
    "Indiranagar 100 Feet Road": (12.9784, 77.6408),
    "Koramangala 4th Block": (12.9352, 77.6245),
    "Jayanagar 4th Block": (12.9299, 77.5848),
    "Malleswaram 8th Cross": (13.0031, 77.5643),
    "Whitefield ITPL": (12.9850, 77.7366),
    "Electronic City Phase 1": (12.8452, 77.6602),
    "HSR Layout Sector 2": (12.9121, 77.6446),
    "Yelahanka New Town": (13.1007, 77.5963),
    "Banashankari 2nd Stage": (12.9255, 77.5468),
}

DEFAULT_LOCATION = (12.9716, 77.5946)

# Curated Bengaluru + Major Indian City / PIN Code lookup for instant offline/fallback resolution
PINCODE_AND_AREA_CENTERS: dict[str, dict[str, Any]] = {
    "560001": {"label": "Bengaluru Central / MG Road (560001)", "lat": 12.9716, "lon": 77.5946, "city": "Bengaluru"},
    "560002": {"label": "Kalasipalyam / KR Market (560002)", "lat": 12.9634, "lon": 77.5775, "city": "Bengaluru"},
    "560003": {"label": "Malleswaram (560003)", "lat": 13.0031, "lon": 77.5643, "city": "Bengaluru"},
    "560004": {"label": "Basavanagudi (560004)", "lat": 12.9406, "lon": 77.5738, "city": "Bengaluru"},
    "560009": {"label": "Majestic / Gandhinagar (560009)", "lat": 12.9767, "lon": 77.5713, "city": "Bengaluru"},
    "560011": {"label": "Jayanagar 4th Block (560011)", "lat": 12.9299, "lon": 77.5848, "city": "Bengaluru"},
    "560024": {"label": "Hebbal (560024)", "lat": 13.0354, "lon": 77.5988, "city": "Bengaluru"},
    "560034": {"label": "Koramangala (560034)", "lat": 12.9352, "lon": 77.6245, "city": "Bengaluru"},
    "560038": {"label": "Indiranagar (560038)", "lat": 12.9784, "lon": 77.6408, "city": "Bengaluru"},
    "560043": {"label": "Kalyan Nagar / Banaswadi (560043)", "lat": 13.0280, "lon": 77.6405, "city": "Bengaluru"},
    "560050": {"label": "Banashankari (560050)", "lat": 12.9255, "lon": 77.5468, "city": "Bengaluru"},
    "560064": {"label": "Yelahanka New Town (560064)", "lat": 13.1007, "lon": 77.5963, "city": "Bengaluru"},
    "560066": {"label": "Whitefield (560066)", "lat": 12.9850, "lon": 77.7366, "city": "Bengaluru"},
    "560076": {"label": "Bannerghatta Road / BTM (560076)", "lat": 12.8933, "lon": 77.5978, "city": "Bengaluru"},
    "560078": {"label": "JP Nagar (560078)", "lat": 12.9063, "lon": 77.5857, "city": "Bengaluru"},
    "560100": {"label": "Electronic City (560100)", "lat": 12.8452, "lon": 77.6602, "city": "Bengaluru"},
    "560102": {"label": "HSR Layout (560102)", "lat": 12.9121, "lon": 77.6446, "city": "Bengaluru"},
    "570001": {"label": "Mysuru Central (570001)", "lat": 12.2958, "lon": 76.6394, "city": "Mysuru"},
    "575001": {"label": "Mangaluru Central (575001)", "lat": 12.8698, "lon": 74.8430, "city": "Mangaluru"},
    "580001": {"label": "Hubballi Central (580001)", "lat": 15.3647, "lon": 75.1240, "city": "Hubballi"},
    "400001": {"label": "Mumbai Fort (400001)", "lat": 18.9388, "lon": 72.8354, "city": "Mumbai"},
    "110001": {"label": "New Delhi Connaught Place (110001)", "lat": 28.6315, "lon": 77.2167, "city": "New Delhi"},
    "600001": {"label": "Chennai Parrys (600001)", "lat": 13.0878, "lon": 80.2785, "city": "Chennai"},
    "500001": {"label": "Hyderabad Abids (500001)", "lat": 17.3910, "lon": 78.4772, "city": "Hyderabad"},
}


def compute_distance_km(
    origin_lat: float,
    origin_lon: float,
    target_lat: float,
    target_lon: float,
) -> float:
    """Calculate geodesic distance in kilometers using Geopy."""
    try:
        return round(geodesic((float(origin_lat), float(origin_lon)), (float(target_lat), float(target_lon))).km, 2)
    except Exception:
        return 0.0


def format_distance_label(distance_km: float) -> str:
    """Format distance human-readably: meters when < 1 km, kilometers when >= 1 km."""
    val_km = max(0.0, float(distance_km))
    meters = int(round(val_km * 1000))
    if meters < 1000:
        return f"{meters} m"
    return f"{val_km:.2f} km"


def compute_distance_details(
    origin_lat: float,
    origin_lon: float,
    target_lat: float,
    target_lon: float,
) -> dict[str, Any]:
    """Compute geodesic distance in kilometers, meters, and formatted display label."""
    try:
        exact_km = float(geodesic((float(origin_lat), float(origin_lon)), (float(target_lat), float(target_lon))).km)
    except Exception:
        exact_km = 0.0
    km = round(exact_km, 2)
    meters = int(round(exact_km * 1000))
    return {
        "distance_km": km,
        "distance_meters": meters,
        "distance_label": f"{meters} m" if meters < 1000 else f"{km:.2f} km",
    }


def build_osm_directions_url(
    origin_lat: float,
    origin_lon: float,
    dest_lat: float,
    dest_lon: float,
) -> str:
    """Generate an OpenStreetMap route URL between origin and pharmacy coordinates."""
    return (
        f"https://www.openstreetmap.org/directions?engine=fossgis_osrm_car"
        f"&route={origin_lat}%2C{origin_lon}%3B{dest_lat}%2C{dest_lon}"
    )


def build_google_maps_url(dest_lat: float, dest_lon: float, label: str = "Pharmacy") -> str:
    """Generate an external Google Maps pin/search URL."""
    return f"https://www.google.com/maps/search/?api=1&query={dest_lat},{dest_lon}"


def build_google_directions_url(
    origin_lat: Optional[float],
    origin_lon: Optional[float],
    dest_lat: float,
    dest_lon: float,
    travel_mode: str = "driving",
) -> str:
    """Generate a real Google Maps turn-by-turn navigation directions URL."""
    mode = (travel_mode or "driving").strip().lower()
    if mode not in ("driving", "walking", "bicycling", "transit"):
        mode = "driving"
    if origin_lat is not None and origin_lon is not None:
        return (
            f"https://www.google.com/maps/dir/?api=1"
            f"&origin={float(origin_lat):.6f},{float(origin_lon):.6f}"
            f"&destination={float(dest_lat):.6f},{float(dest_lon):.6f}"
            f"&travelmode={mode}"
        )
    return (
        f"https://www.google.com/maps/dir/?api=1"
        f"&destination={float(dest_lat):.6f},{float(dest_lon):.6f}"
        f"&travelmode={mode}"
    )


def _decode_google_polyline(encoded: str) -> list[list[float]]:
    """Decode an encoded Google Maps overview polyline string into [[lat, lon], ...]."""
    points: list[list[float]] = []
    index = 0
    lat = 0
    lng = 0
    length = len(encoded or "")
    while index < length:
        for is_lng in (False, True):
            shift = 0
            result = 0
            while index < length:
                b = ord(encoded[index]) - 63
                index += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            delta = ~(result >> 1) if (result & 1) else (result >> 1)
            if is_lng:
                lng += delta
            else:
                lat += delta
        points.append([round(lat * 1e-5, 6), round(lng * 1e-5, 6)])
    return points


def _clean_html_tags(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text or "")).strip()


def geocode_area_city_or_pin(
    query: str,
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, str, Optional[dict[str, Any]]]:
    """Resolve an Area, City, or 6-digit PIN code using local index, DB pharmacies, Google Geocoding API, or OSM Nominatim."""
    clean_q = (query or "").strip()
    if len(clean_q) < 2:
        return False, "Enter at least 2 characters for an area, city, or 6-digit PIN code.", None

    q_lower = clean_q.lower()
    pin_match = re.search(r"\b(\d{6})\b", clean_q)
    if pin_match:
        pin = pin_match.group(1)
        if pin in PINCODE_AND_AREA_CENTERS:
            c = PINCODE_AND_AREA_CENTERS[pin]
            return True, f"Resolved PIN {pin}: {c['label']}", {
                "label": c["label"],
                "latitude": float(c["lat"]),
                "longitude": float(c["lon"]),
                "city": c["city"],
                "pincode": pin,
                "source": "Local PIN Directory",
            }

    for area_name, (alat, alon) in BENGALURU_LOCATIONS.items():
        if q_lower in area_name.lower() or area_name.lower().split("(")[0].strip() in q_lower:
            return True, f"Resolved locality: {area_name}", {
                "label": area_name,
                "latitude": float(alat),
                "longitude": float(alon),
                "city": "Bengaluru",
                "pincode": "",
                "source": "Local Area Directory",
            }

    for pin, c in PINCODE_AND_AREA_CENTERS.items():
        if q_lower in c["label"].lower() or q_lower == c["city"].lower():
            return True, f"Resolved area: {c['label']}", {
                "label": c["label"],
                "latitude": float(c["lat"]),
                "longitude": float(c["lon"]),
                "city": c["city"],
                "pincode": pin,
                "source": "Local Area Directory",
            }

    # Check approved DB pharmacies matching PIN / City / Address
    like_pat = f"%{clean_q}%"
    db_matches = fetch_all(
        """
        SELECT p.latitude, p.longitude, p.city, p.pincode, p.address
        FROM Pharmacies p
        INNER JOIN Users u ON u.user_id = p.owner_id
        WHERE p.status = 'Approved'
          AND u.is_active = 1
          AND (
              LOWER(p.pincode) LIKE LOWER(?)
              OR LOWER(p.city) LIKE LOWER(?)
              OR LOWER(p.address) LIKE LOWER(?)
              OR LOWER(p.name) LIKE LOWER(?)
          )
        """,
        (like_pat, like_pat, like_pat, like_pat),
        db_path=db_path,
    )
    if db_matches:
        avg_lat = round(sum(float(r["latitude"]) for r in db_matches) / len(db_matches), 6)
        avg_lon = round(sum(float(r["longitude"]) for r in db_matches) / len(db_matches), 6)
        return True, f"Matched {len(db_matches)} approved pharmacy area(s) for '{clean_q}'.", {
            "label": clean_q,
            "latitude": avg_lat,
            "longitude": avg_lon,
            "city": str(db_matches[0].get("city") or ""),
            "pincode": str(db_matches[0].get("pincode") or ""),
            "source": "Pharmacy Registry",
        }

    # Live Google Geocoding API when GOOGLE_MAPS_API_KEY is configured
    gmaps_key = get_google_maps_api_key()
    if gmaps_key:
        try:
            resp = requests.get(
                "https://maps.googleapis.com/maps/api/geocode/json",
                params={"address": clean_q, "components": "country:IN", "key": gmaps_key},
                timeout=5,
            )
            payload = resp.json() if resp.status_code == 200 else {}
            status = str(payload.get("status", ""))
            if status == "OK" and payload.get("results"):
                top = payload["results"][0]
                loc = top["geometry"]["location"]
                return True, f"Geocoded via Google Maps: {top.get('formatted_address', clean_q)}", {
                    "label": top.get("formatted_address", clean_q),
                    "latitude": round(float(loc["lat"]), 6),
                    "longitude": round(float(loc["lng"]), 6),
                    "city": clean_q,
                    "pincode": pin_match.group(1) if pin_match else "",
                    "source": "Google Geocoding API",
                }
            if status == "REQUEST_DENIED":
                return False, "Google Geocoding API rejected the request. Check GOOGLE_MAPS_API_KEY restrictions in .env.", None
            if status == "OVER_QUERY_LIMIT":
                return False, "Google Geocoding API quota exceeded. Please try again later.", None
        except (requests.RequestException, OSError, ValueError):
            return False, "Unable to reach Google Geocoding service. Check internet connectivity or enter coordinates.", None

    # Public OpenStreetMap Nominatim fallback when Google key is absent
    try:
        resp = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"format": "json", "q": clean_q, "countrycodes": "in", "limit": 1},
            headers={"User-Agent": "MediFindAI-MedicalConnect/1.0"},
            timeout=4,
        )
        if resp.status_code == 200:
            items = resp.json()
            if isinstance(items, list) and items:
                top = items[0]
                return True, f"Geocoded area: {top.get('display_name', clean_q)}", {
                    "label": str(top.get("display_name", clean_q)).split(", India")[0],
                    "latitude": round(float(top["lat"]), 6),
                    "longitude": round(float(top["lon"]), 6),
                    "city": clean_q,
                    "pincode": pin_match.group(1) if pin_match else "",
                    "source": "OpenStreetMap Nominatim",
                }
    except (requests.RequestException, OSError, ValueError):
        pass

    return False, f"Could not find coordinates for '{clean_q}'. Try a Bengaluru area, 6-digit PIN code (e.g., 560038), or GPS.", None


def fetch_route_directions(
    origin_lat: float,
    origin_lon: float,
    dest_lat: float,
    dest_lon: float,
    travel_mode: str = "driving",
) -> dict[str, Any]:
    """Fetch real driving/walking route geometry & ETA via Google Directions API or OSRM fallback."""
    dist_info = compute_distance_details(origin_lat, origin_lon, dest_lat, dest_lon)
    gmaps_url = build_google_directions_url(origin_lat, origin_lon, dest_lat, dest_lon, travel_mode=travel_mode)
    osm_url = build_osm_directions_url(origin_lat, origin_lon, dest_lat, dest_lon)

    gmaps_key = get_google_maps_api_key()
    mode = (travel_mode or "driving").strip().lower()
    if mode not in ("driving", "walking", "bicycling", "transit"):
        mode = "driving"

    if gmaps_key:
        try:
            resp = requests.get(
                "https://maps.googleapis.com/maps/api/directions/json",
                params={
                    "origin": f"{float(origin_lat)},{float(origin_lon)}",
                    "destination": f"{float(dest_lat)},{float(dest_lon)}",
                    "mode": mode,
                    "key": gmaps_key,
                },
                timeout=5,
            )
            data = resp.json() if resp.status_code == 200 else {}
            if data.get("status") == "OK" and data.get("routes"):
                route = data["routes"][0]
                leg = route["legs"][0]
                poly = route.get("overview_polyline", {}).get("points", "")
                pts = _decode_google_polyline(poly) if poly else [[float(origin_lat), float(origin_lon)], [float(dest_lat), float(dest_lon)]]
                steps = [
                    f"{_clean_html_tags(s.get('html_instructions', ''))} ({s.get('distance', {}).get('text', '')})"
                    for s in leg.get("steps", [])[:8]
                ]
                return {
                    "ok": True,
                    "source": "Google Maps Directions API",
                    "points": pts,
                    "distance_text": leg.get("distance", {}).get("text", dist_info["distance_label"]),
                    "duration_text": leg.get("duration", {}).get("text", ""),
                    "direct_distance_km": dist_info["distance_km"],
                    "direct_distance_label": dist_info["distance_label"],
                    "steps": steps,
                    "google_maps_url": gmaps_url,
                    "osm_url": osm_url,
                    "warning": "",
                }
        except (requests.RequestException, OSError, ValueError):
            pass

    # OSRM Public Routing Fallback
    osrm_profile = "foot" if mode == "walking" else "driving"
    try:
        osrm_resp = requests.get(
            f"https://router.project-osrm.org/route/v1/{osrm_profile}/{float(origin_lon)},{float(origin_lat)};{float(dest_lon)},{float(dest_lat)}",
            params={"overview": "full", "geometries": "geojson", "steps": "true"},
            headers={"User-Agent": "MediFindAI-MedicalConnect/1.0"},
            timeout=4,
        )
        if osrm_resp.status_code == 200:
            odata = osrm_resp.json()
            if odata.get("code") == "Ok" and odata.get("routes"):
                oroute = odata["routes"][0]
                coords = oroute.get("geometry", {}).get("coordinates", [])
                pts = [[round(float(c[1]), 6), round(float(c[0]), 6)] for c in coords if len(c) >= 2]
                road_km = round(float(oroute.get("distance", 0.0)) / 1000.0, 2)
                dur_min = max(1, int(round(float(oroute.get("duration", 0.0)) / 60.0)))
                steps = []
                for leg in oroute.get("legs", [])[:1]:
                    for stp in leg.get("steps", [])[:8]:
                        name = stp.get("name") or stp.get("maneuver", {}).get("type", "Continue")
                        s_dist = int(round(float(stp.get("distance", 0))))
                        steps.append(f"{name} ({s_dist} m)")
                return {
                    "ok": True,
                    "source": "OSRM Road Route Preview",
                    "points": pts or [[float(origin_lat), float(origin_lon)], [float(dest_lat), float(dest_lon)]],
                    "distance_text": format_distance_label(road_km),
                    "duration_text": f"~{dur_min} min",
                    "direct_distance_km": dist_info["distance_km"],
                    "direct_distance_label": dist_info["distance_label"],
                    "steps": steps,
                    "google_maps_url": gmaps_url,
                    "osm_url": osm_url,
                    "warning": "",
                }
    except (requests.RequestException, OSError, ValueError):
        pass

    return {
        "ok": True,
        "source": "Geodesic Straight-Line Preview",
        "points": [[float(origin_lat), float(origin_lon)], [float(dest_lat), float(dest_lon)]],
        "distance_text": dist_info["distance_label"],
        "duration_text": "",
        "direct_distance_km": dist_info["distance_km"],
        "direct_distance_label": dist_info["distance_label"],
        "steps": ["Click 'Get Directions' to open live Google Maps turn-by-turn navigation."],
        "google_maps_url": gmaps_url,
        "osm_url": osm_url,
        "warning": "Live road routing service unavailable; showing direct geodesic distance and Google Maps navigation link.",
    }


def search_nearby_pharmacies_db(
    user_lat: float,
    user_lon: float,
    radius_km: Optional[float] = 5.0,
    area_or_pin: str = "",
    medicine_q: str = "",
    only_with_stock: bool = True,
    sort_by: str = "nearest",
    include_demo: bool = True,
    db_path: Optional[str | Path] = None,
) -> list[dict[str, Any]]:
    """Query approved active pharmacies, apply area/PIN/medicine/radius filters, compute m/km distances, and sort."""
    ok_coord, _ = validate_coordinates(user_lat, user_lon)
    if not ok_coord:
        user_lat, user_lon = DEFAULT_LOCATION

    join_clause = "INNER JOIN Inventory i ON i.pharmacy_id = p.pharmacy_id" if only_with_stock else "LEFT JOIN Inventory i ON i.pharmacy_id = p.pharmacy_id"
    stock_filter = "AND i.quantity > 0" if only_with_stock else ""
    demo_filter = "" if include_demo else "AND p.is_demo_data = 0"

    rows = fetch_all(
        f"""
        SELECT
            p.pharmacy_id,
            p.name,
            p.address,
            p.city,
            p.pincode,
            p.contact_number,
            p.latitude,
            p.longitude,
            p.status,
            p.is_demo_data,
            COUNT(DISTINCT CASE WHEN i.quantity > 0 THEN i.medicine_id END) AS sku_count,
            COALESCE(SUM(CASE WHEN i.quantity > 0 THEN i.quantity ELSE 0 END), 0) AS total_units,
            MAX(i.updated_at) AS last_stock_update
        FROM Pharmacies p
        INNER JOIN Users u ON u.user_id = p.owner_id
        {join_clause}
        WHERE p.status = 'Approved'
          AND u.is_active = 1
          {stock_filter}
          {demo_filter}
        GROUP BY p.pharmacy_id
        """,
        db_path=db_path,
    )

    clean_area = (area_or_pin or "").strip().lower()
    clean_med = (medicine_q or "").strip().lower()
    med_pharmacy_ids: Optional[set[int]] = None
    if clean_med:
        pat = f"%{clean_med}%"
        med_rows = fetch_all(
            """
            SELECT DISTINCT i.pharmacy_id
            FROM Inventory i
            INNER JOIN Medicines m ON m.medicine_id = i.medicine_id
            WHERE i.quantity > 0
              AND (LOWER(m.name) LIKE ? OR LOWER(m.kannada_name) LIKE ? OR LOWER(m.aliases) LIKE ? OR LOWER(m.category) LIKE ?)
            """,
            (pat, pat, pat, pat),
            db_path=db_path,
        )
        med_pharmacy_ids = {int(r["pharmacy_id"]) for r in med_rows}

    results: list[dict[str, Any]] = []
    for ph in rows:
        pid = int(ph["pharmacy_id"])
        if med_pharmacy_ids is not None and pid not in med_pharmacy_ids:
            continue
        if clean_area:
            haystack = f"{ph.get('name', '')} {ph.get('address', '')} {ph.get('city', '')} {ph.get('pincode', '')}".lower()
            area_tokens = [t for t in re.split(r"[\s,]+", clean_area) if len(t) >= 2]
            if area_tokens and not any(tok in haystack for tok in area_tokens):
                continue

        dinfo = compute_distance_details(user_lat, user_lon, float(ph["latitude"]), float(ph["longitude"]))
        if radius_km is not None and dinfo["distance_km"] > float(radius_km):
            continue

        ph_item = dict(ph)
        ph_item.update(dinfo)
        ph_item["is_registered_partner"] = True
        ph_item["source"] = "MediFind Partner Registry"
        ph_item["google_directions_url"] = build_google_directions_url(
            user_lat, user_lon, float(ph["latitude"]), float(ph["longitude"])
        )
        ph_item["osm_directions_url"] = build_osm_directions_url(
            user_lat, user_lon, float(ph["latitude"]), float(ph["longitude"])
        )
        results.append(ph_item)

    if sort_by == "stock":
        results.sort(key=lambda r: (-int(r.get("total_units") or 0), int(r["distance_meters"]), str(r["name"])))
    elif sort_by == "name":
        results.sort(key=lambda r: (str(r["name"]).lower(), int(r["distance_meters"])))
    else:
        results.sort(key=lambda r: (int(r["distance_meters"]), -int(r.get("total_units") or 0), str(r["name"])))
    return results


_DISCOVERY_CACHE: dict[tuple[float, float, float, bool], tuple[float, dict[str, Any]]] = {}
_DISCOVERY_CACHE_TTL_S = 180.0


def _format_osm_address(tags: dict[str, Any], lat: float, lon: float) -> str:
    parts = [
        str(tags.get("addr:housename") or "").strip(),
        str(tags.get("addr:housenumber") or "").strip(),
        str(tags.get("addr:street") or "").strip(),
        str(tags.get("addr:suburb") or tags.get("addr:neighbourhood") or "").strip(),
        str(tags.get("addr:city") or tags.get("addr:town") or tags.get("addr:village") or "").strip(),
        str(tags.get("addr:postcode") or "").strip(),
    ]
    cleaned = ", ".join(p for p in parts if p)
    if cleaned:
        return cleaned
    full_addr = str(tags.get("addr:full") or "").strip()
    if full_addr:
        return full_addr
    return f"Coordinates {lat:.4f}, {lon:.4f}"


def discover_real_pharmacies_within_radius(
    user_lat: float,
    user_lon: float,
    radius_km: float = 5.0,
    area_or_pin: str = "",
    use_cache: bool = True,
) -> dict[str, Any]:
    """Detect real nearby pharmacies within radius_km via Google Places API or OpenStreetMap Overpass API."""
    ok_c, _ = validate_coordinates(user_lat, user_lon)
    if not ok_c:
        return {"pharmacies": [], "source": "None", "warning": "Invalid GPS coordinates provided."}

    r_km = min(max(float(radius_km or 5.0), 0.5), 25.0)
    radius_m = int(round(r_km * 1000))
    gmaps_key = get_google_maps_api_key()
    cache_key = (round(float(user_lat), 3), round(float(user_lon), 3), round(r_km, 1), bool(gmaps_key))

    now_ts = time.time()
    cached_payload: Optional[dict[str, Any]] = None
    if use_cache and cache_key in _DISCOVERY_CACHE:
        ts_saved, payload_saved = _DISCOVERY_CACHE[cache_key]
        if now_ts - ts_saved <= _DISCOVERY_CACHE_TTL_S:
            cached_payload = dict(payload_saved)

    if cached_payload is None:
        discovered: list[dict[str, Any]] = []
        warning_msg = ""
        source_used = ""

        # 1. Try Google Places Nearby Search when GOOGLE_MAPS_API_KEY is configured
        if gmaps_key:
            try:
                resp = requests.get(
                    "https://maps.googleapis.com/maps/api/place/nearbysearch/json",
                    params={
                        "location": f"{float(user_lat)},{float(user_lon)}",
                        "radius": radius_m,
                        "type": "pharmacy",
                        "key": gmaps_key,
                    },
                    timeout=5,
                )
                gdata = resp.json() if resp.status_code == 200 else {}
                g_status = str(gdata.get("status", ""))
                if g_status in ("OK", "ZERO_RESULTS"):
                    source_used = "Google Places API"
                    for idx, pl in enumerate(gdata.get("results", []), start=1):
                        loc = (pl.get("geometry") or {}).get("location") or {}
                        plat = loc.get("lat")
                        plon = loc.get("lng")
                        if plat is None or plon is None:
                            continue
                        dinfo = compute_distance_details(user_lat, user_lon, float(plat), float(plon))
                        if dinfo["distance_km"] > r_km:
                            continue
                        addr = str(pl.get("vicinity") or pl.get("formatted_address") or "")
                        pin_tok = next((t for t in reversed(addr.split()) if len(t) == 6 and t.isdigit()), "")
                        discovered.append(
                            {
                                "pharmacy_id": -(1000 + idx),
                                "name": str(pl.get("name") or "Pharmacy"),
                                "address": addr or f"Coordinates {float(plat):.4f}, {float(plon):.4f}",
                                "city": "",
                                "pincode": pin_tok,
                                "contact_number": "See Google Maps listing",
                                "latitude": round(float(plat), 6),
                                "longitude": round(float(plon), 6),
                                "status": "Discovered",
                                "is_demo_data": 0,
                                "is_registered_partner": False,
                                "source": "Google Places API",
                                "sku_count": 0,
                                "total_units": 0,
                                "last_stock_update": "",
                                "rating": pl.get("rating"),
                                "open_now": (pl.get("opening_hours") or {}).get("open_now"),
                                **dinfo,
                                "google_directions_url": build_google_directions_url(user_lat, user_lon, float(plat), float(plon)),
                                "osm_directions_url": build_osm_directions_url(user_lat, user_lon, float(plat), float(plon)),
                            }
                        )
                elif g_status in ("REQUEST_DENIED", "OVER_QUERY_LIMIT"):
                    warning_msg = f"Google Places API returned {g_status}; checking OpenStreetMap nearby pharmacies instead."
            except (requests.RequestException, OSError, ValueError):
                warning_msg = "Unable to reach Google Places API; checking OpenStreetMap nearby pharmacies instead."

        # 2. Query OpenStreetMap (fast Nominatim bounded pharmacy search, then Overpass fallback) within radius_km
        if not source_used:
            osm_success = False
            try:
                lat_d = r_km / 110.574
                lon_d = r_km / (111.320 * max(0.2, math.cos(math.radians(float(user_lat)))))
                viewbox = (
                    f"{float(user_lon) - lon_d:.6f},{float(user_lat) + lat_d:.6f},"
                    f"{float(user_lon) + lon_d:.6f},{float(user_lat) - lat_d:.6f}"
                )
                nresp = requests.get(
                    "https://nominatim.openstreetmap.org/search",
                    params={
                        "format": "jsonv2",
                        "amenity": "pharmacy",
                        "viewbox": viewbox,
                        "bounded": 1,
                        "limit": 35,
                        "extratags": 1,
                        "addressdetails": 1,
                    },
                    headers={"User-Agent": "MediFindAI-MedicalConnect/1.0"},
                    timeout=5,
                )
                if nresp.status_code == 200:
                    nitems = nresp.json()
                    if isinstance(nitems, list) and nitems:
                        osm_success = True
                        source_used = "OpenStreetMap Live Discovery"
                        for idx, row in enumerate(nitems, start=1):
                            plat = row.get("lat")
                            plon = row.get("lon")
                            if plat is None or plon is None:
                                continue
                            dinfo = compute_distance_details(user_lat, user_lon, float(plat), float(plon))
                            if dinfo["distance_km"] > r_km:
                                continue
                            addr_dict = row.get("address") or {}
                            extra = row.get("extratags") or {}
                            name = str(
                                row.get("name")
                                or addr_dict.get("amenity")
                                or extra.get("brand")
                                or extra.get("operator")
                                or ""
                            ).strip()
                            if not name:
                                road_hint = str(addr_dict.get("road") or addr_dict.get("suburb") or "").strip()
                                name = f"Local Pharmacy ({road_hint})" if road_hint else "Local Pharmacy (OpenStreetMap)"
                            addr_parts = [
                                str(addr_dict.get("house_number") or "").strip(),
                                str(addr_dict.get("road") or "").strip(),
                                str(addr_dict.get("suburb") or addr_dict.get("neighbourhood") or "").strip(),
                                str(addr_dict.get("city") or addr_dict.get("town") or addr_dict.get("village") or "").strip(),
                                str(addr_dict.get("postcode") or "").strip(),
                            ]
                            addr_str = ", ".join(p for p in addr_parts if p) or str(row.get("display_name") or "").split(", India")[0]
                            phone = str(extra.get("phone") or extra.get("contact:phone") or extra.get("contact:mobile") or "Not listed on OSM").strip()
                            pin = str(addr_dict.get("postcode") or "").strip()
                            discovered.append(
                                {
                                    "pharmacy_id": -(3000 + idx),
                                    "name": name,
                                    "address": addr_str,
                                    "city": str(addr_dict.get("city") or addr_dict.get("town") or addr_dict.get("state_district") or ""),
                                    "pincode": pin,
                                    "contact_number": phone,
                                    "latitude": round(float(plat), 6),
                                    "longitude": round(float(plon), 6),
                                    "status": "Discovered",
                                    "is_demo_data": 0,
                                    "is_registered_partner": False,
                                    "source": "OpenStreetMap Live Discovery",
                                    "opening_hours": str(extra.get("opening_hours") or "").strip(),
                                    "sku_count": 0,
                                    "total_units": 0,
                                    "last_stock_update": "",
                                    **dinfo,
                                    "google_directions_url": build_google_directions_url(user_lat, user_lon, float(plat), float(plon)),
                                    "osm_directions_url": build_osm_directions_url(user_lat, user_lon, float(plat), float(plon)),
                                }
                            )
            except (requests.RequestException, OSError, ValueError):
                pass

            if not osm_success:
                ql = (
                    f"[out:json][timeout:6];"
                    f"("
                    f'node["amenity"="pharmacy"](around:{radius_m},{float(user_lat):.6f},{float(user_lon):.6f});'
                    f'way["amenity"="pharmacy"](around:{radius_m},{float(user_lat):.6f},{float(user_lon):.6f});'
                    f");out center 25;"
                )
                try:
                    oresp = requests.post(
                        "https://overpass-api.de/api/interpreter",
                        data={"data": ql},
                        headers={"User-Agent": "MediFindAI-MedicalConnect/1.0"},
                        timeout=4,
                    )
                    if oresp.status_code == 200:
                        odata = oresp.json()
                        elements = odata.get("elements")
                        if isinstance(elements, list):
                            osm_success = True
                            source_used = "OpenStreetMap Live Discovery"
                            for idx, el in enumerate(elements, start=1):
                                plat = el.get("lat")
                                plon = el.get("lon")
                                if (plat is None or plon is None) and isinstance(el.get("center"), dict):
                                    plat = el["center"].get("lat")
                                    plon = el["center"].get("lon")
                                if plat is None or plon is None:
                                    continue
                                tags = el.get("tags") or {}
                                dinfo = compute_distance_details(user_lat, user_lon, float(plat), float(plon))
                                if dinfo["distance_km"] > r_km:
                                    continue
                                name = str(
                                    tags.get("name")
                                    or tags.get("name:en")
                                    or tags.get("brand")
                                    or tags.get("operator")
                                    or ""
                                ).strip()
                                if not name:
                                    street_hint = str(tags.get("addr:street") or tags.get("addr:suburb") or "").strip()
                                    name = f"Local Pharmacy ({street_hint})" if street_hint else "Local Pharmacy (OpenStreetMap)"
                                addr = _format_osm_address(tags, float(plat), float(plon))
                                phone = str(
                                    tags.get("phone")
                                    or tags.get("contact:phone")
                                    or tags.get("contact:mobile")
                                    or "Not listed on OSM"
                                ).strip()
                                pin = str(tags.get("addr:postcode") or "").strip()
                                discovered.append(
                                    {
                                        "pharmacy_id": -(2000 + idx),
                                        "name": name,
                                        "address": addr,
                                        "city": str(tags.get("addr:city") or tags.get("addr:town") or ""),
                                        "pincode": pin,
                                        "contact_number": phone,
                                        "latitude": round(float(plat), 6),
                                        "longitude": round(float(plon), 6),
                                        "status": "Discovered",
                                        "is_demo_data": 0,
                                        "is_registered_partner": False,
                                        "source": "OpenStreetMap Live Discovery",
                                        "opening_hours": str(tags.get("opening_hours") or "").strip(),
                                        "sku_count": 0,
                                        "total_units": 0,
                                        "last_stock_update": "",
                                        **dinfo,
                                        "google_directions_url": build_google_directions_url(user_lat, user_lon, float(plat), float(plon)),
                                        "osm_directions_url": build_osm_directions_url(user_lat, user_lon, float(plat), float(plon)),
                                    }
                                )
                except (requests.RequestException, OSError, ValueError):
                    pass

            if not osm_success and not source_used:
                source_used = "Unavailable"
                if not warning_msg:
                    warning_msg = "Live nearby pharmacy lookup is temporarily unreachable; showing MediFind pharmacies within radius."

        discovered.sort(key=lambda item: (int(item["distance_meters"]), str(item["name"]).lower()))
        cached_payload = {
            "pharmacies": discovered,
            "source": source_used,
            "warning": warning_msg,
        }
        if use_cache:
            _DISCOVERY_CACHE[cache_key] = (now_ts, dict(cached_payload))

    out_items = [dict(it) for it in cached_payload.get("pharmacies", [])]
    clean_area = (area_or_pin or "").strip().lower()
    if clean_area:
        tokens = [t for t in re.split(r"[\s,]+", clean_area) if len(t) >= 2]
        if tokens:
            out_items = [
                it for it in out_items
                if any(
                    tok in f"{it.get('name', '')} {it.get('address', '')} {it.get('city', '')} {it.get('pincode', '')}".lower()
                    for tok in tokens
                )
            ]

    return {
        "pharmacies": out_items,
        "source": cached_payload.get("source", ""),
        "warning": cached_payload.get("warning", ""),
    }


def combine_nearby_pharmacies(
    db_pharmacies: Iterable[dict[str, Any]],
    discovered_pharmacies: Iterable[dict[str, Any]],
    radius_km: Optional[float] = 5.0,
    sort_by: str = "nearest",
) -> list[dict[str, Any]]:
    """Combine MediFind DB pharmacies and live discovered pharmacies strictly within radius_km without duplicates."""
    merged: list[dict[str, Any]] = []
    for row in db_pharmacies:
        if radius_km is not None and float(row.get("distance_km", 0.0)) > float(radius_km):
            continue
        item = dict(row)
        item.setdefault("is_registered_partner", True)
        merged.append(item)

    for ext in discovered_pharmacies:
        if radius_km is not None and float(ext.get("distance_km", 0.0)) > float(radius_km):
            continue
        ext_lat = float(ext["latitude"])
        ext_lon = float(ext["longitude"])
        ext_name = str(ext.get("name") or "").strip().lower()
        is_dup = False
        for existing in merged:
            gap_km = compute_distance_km(ext_lat, ext_lon, float(existing["latitude"]), float(existing["longitude"]))
            ex_name = str(existing.get("name") or "").replace("[demo]", "").strip().lower()
            if gap_km <= 0.06 or (gap_km <= 0.15 and (ext_name in ex_name or ex_name in ext_name)):
                is_dup = True
                break
        if not is_dup:
            merged.append(dict(ext))

    if sort_by == "stock":
        merged.sort(key=lambda r: (-int(r.get("total_units") or 0), int(r["distance_meters"]), str(r["name"])))
    elif sort_by == "name":
        merged.sort(key=lambda r: (str(r["name"]).lower(), int(r["distance_meters"])))
    else:
        merged.sort(
            key=lambda r: (
                int(r["distance_meters"]),
                0 if r.get("is_registered_partner", True) else 1,
                str(r["name"]).lower(),
            )
        )
    return merged


def save_user_location_consent(
    user_id: Optional[int],
    permission_granted: bool,
    latitude: Optional[float],
    longitude: Optional[float],
    accuracy_meters: float = 0.0,
    source: str = "gps",
    area_label: str = "",
    db_path: Optional[str | Path] = None,
) -> Tuple[bool, str]:
    """Store user coordinates ONLY when permission_granted is explicitly True; delete if revoked/denied."""
    if not permission_granted:
        if user_id is not None:
            clear_user_location_consent(int(user_id), db_path=db_path)
        return False, "Location permission not granted — user coordinates were not saved to the database."

    if latitude is None or longitude is None:
        return False, "Missing latitude/longitude coordinates."
    ok_c, msg_c = validate_coordinates(float(latitude), float(longitude))
    if not ok_c:
        return False, msg_c
    if user_id is None:
        return True, "GPS location active for current browser session (not persisted without user account)."

    with transaction(db_path) as conn:
        existing = conn.execute(
            "SELECT location_id FROM User_Location_Sessions WHERE user_id = ?",
            (int(user_id),),
        ).fetchone()
        if existing is None:
            conn.execute(
                """
                INSERT INTO User_Location_Sessions (user_id, permission_granted, latitude, longitude, accuracy_meters, source, area_label, updated_at)
                VALUES (?, 1, ?, ?, ?, ?, ?, datetime('now', 'localtime'))
                """,
                (
                    int(user_id),
                    round(float(latitude), 6),
                    round(float(longitude), 6),
                    max(0.0, float(accuracy_meters or 0.0)),
                    (source or "gps")[:32],
                    (area_label or "")[:200],
                ),
            )
        else:
            conn.execute(
                """
                UPDATE User_Location_Sessions
                SET permission_granted = 1,
                    latitude = ?,
                    longitude = ?,
                    accuracy_meters = ?,
                    source = ?,
                    area_label = ?,
                    updated_at = datetime('now', 'localtime')
                WHERE user_id = ?
                """,
                (
                    round(float(latitude), 6),
                    round(float(longitude), 6),
                    max(0.0, float(accuracy_meters or 0.0)),
                    (source or "gps")[:32],
                    (area_label or "")[:200],
                    int(user_id),
                ),
            )
    return True, "Consented GPS location updated cleanly."


def clear_user_location_consent(user_id: int, db_path: Optional[str | Path] = None) -> None:
    """Remove any stored precise user coordinates for user_id."""
    with transaction(db_path) as conn:
        conn.execute("DELETE FROM User_Location_Sessions WHERE user_id = ?", (int(user_id),))


def get_user_location_consent(user_id: int, db_path: Optional[str | Path] = None) -> Optional[dict[str, Any]]:
    """Return user's last explicitly consented GPS location if permission_granted=1."""
    return fetch_one(
        "SELECT * FROM User_Location_Sessions WHERE user_id = ? AND permission_granted = 1",
        (int(user_id),),
        db_path=db_path,
    )


def create_pharmacies_map(
    user_lat: float,
    user_lon: float,
    pharmacies: Iterable[dict[str, Any]],
    zoom_start: int = 12,
    route_points: Optional[list[list[float]]] = None,
) -> folium.Map:
    """Build a Folium OpenStreetMap centered on the user with blue user pin, green pharmacy pins, and optional route."""
    fmap = folium.Map(location=[user_lat, user_lon], zoom_start=zoom_start, tiles="OpenStreetMap")

    folium.Marker(
        location=[user_lat, user_lon],
        popup="Your Current Location",
        tooltip="You are here (Blue Marker)",
        icon=folium.Icon(color="blue", icon="user", prefix="fa"),
    ).add_to(fmap)

    for ph in pharmacies:
        lat = ph.get("latitude")
        lon = ph.get("longitude")
        if lat is None or lon is None:
            continue
        dist = ph.get("distance_km")
        dist_text = format_distance_label(dist) + " away" if dist is not None else ""
        popup_html = (
            f"<b>{ph.get('name', 'Pharmacy')}</b><br>"
            f"{ph.get('address', '')}<br>"
            f"PIN: {ph.get('pincode', '')}<br>"
            f"Tel: {ph.get('contact_number', '')}<br>"
            f"{dist_text}"
        )
        folium.Marker(
            location=[float(lat), float(lon)],
            popup=folium.Popup(popup_html, max_width=280),
            tooltip=f"{ph.get('name', 'Pharmacy')} ({dist_text})" if dist_text else ph.get("name", "Pharmacy"),
            icon=folium.Icon(color="green", icon="plus-square", prefix="fa"),
        ).add_to(fmap)

    if route_points and len(route_points) >= 2:
        folium.PolyLine(route_points, color="#0E5CD6", weight=5, opacity=0.85, tooltip="Route to Pharmacy").add_to(fmap)

    return fmap
