"""OpenStreetMap, Geopy distance, and manual location helpers."""

from typing import Any, Iterable, Optional, Tuple

import folium
from geopy.distance import geodesic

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
    """Generate an external map pin URL as a secondary directions convenience."""
    return f"https://www.google.com/maps/search/?api=1&query={dest_lat},{dest_lon}"


def create_pharmacies_map(
    user_lat: float,
    user_lon: float,
    pharmacies: Iterable[dict[str, Any]],
    zoom_start: int = 12,
) -> folium.Map:
    """Build a Folium OpenStreetMap centered on the user with approved pharmacy markers."""
    fmap = folium.Map(location=[user_lat, user_lon], zoom_start=zoom_start, tiles="OpenStreetMap")

    folium.Marker(
        location=[user_lat, user_lon],
        popup="Your Selected Location",
        tooltip="You are here",
        icon=folium.Icon(color="blue", icon="user", prefix="fa"),
    ).add_to(fmap)

    for ph in pharmacies:
        lat = ph.get("latitude")
        lon = ph.get("longitude")
        if lat is None or lon is None:
            continue
        dist = ph.get("distance_km")
        dist_text = f"{dist:.2f} km away" if dist is not None else ""
        popup_html = (
            f"<b>{ph.get('name', 'Pharmacy')}</b><br>"
            f"{ph.get('address', '')}<br>"
            f"Tel: {ph.get('contact_number', '')}<br>"
            f"{dist_text}"
        )
        folium.Marker(
            location=[float(lat), float(lon)],
            popup=folium.Popup(popup_html, max_width=280),
            tooltip=f"{ph.get('name', 'Pharmacy')} ({dist_text})" if dist_text else ph.get("name", "Pharmacy"),
            icon=folium.Icon(color="green", icon="plus-square", prefix="fa"),
        ).add_to(fmap)

    return fmap
