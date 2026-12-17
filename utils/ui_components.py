"""Reusable MediFind AI healthcare UI components, asset encoders, and mockup-matched builders."""

import base64
from functools import lru_cache
from html import escape
from io import BytesIO
from pathlib import Path
import re
from typing import Any, Optional

from PIL import Image, ImageDraw
import streamlit as st

BASE_DIR = Path(__file__).resolve().parent.parent
ASSETS_DIR = BASE_DIR / "assets"
LOGO_PATH = ASSETS_DIR / "logo.png"

PORTAL_SVGS = {
    "customer": (
        '<svg width="44" height="44" viewBox="0 0 48 48" fill="none" xmlns="http://www.w3.org/2000/svg">'
        '<rect width="48" height="48" rx="14" fill="#E8F2FF"/>'
        '<path d="M24 12C17.9 12 13 16.9 13 23C13 31.2 24 38 24 38C24 38 35 31.2 35 23C35 16.9 30.1 12 24 12Z" fill="#0E5CD6"/>'
        '<rect x="22" y="17.5" width="4" height="11" rx="1.5" fill="#FFFFFF"/>'
        '<rect x="18.5" y="21" width="11" height="4" rx="1.5" fill="#FFFFFF"/>'
        "</svg>"
    ),
    "pharmacy": (
        '<svg width="44" height="44" viewBox="0 0 48 48" fill="none" xmlns="http://www.w3.org/2000/svg">'
        '<rect width="48" height="48" rx="14" fill="#E6F7F4"/>'
        '<rect x="12" y="14" width="24" height="22" rx="4" fill="#0D9488"/>'
        '<rect x="16" y="10" width="16" height="6" rx="2" fill="#0E5CD6"/>'
        '<rect x="22" y="19" width="4" height="12" rx="1.5" fill="#FFFFFF"/>'
        '<rect x="18" y="23" width="12" height="4" rx="1.5" fill="#FFFFFF"/>'
        "</svg>"
    ),
    "admin": (
        '<svg width="44" height="44" viewBox="0 0 48 48" fill="none" xmlns="http://www.w3.org/2000/svg">'
        '<rect width="48" height="48" rx="14" fill="#EEF2FF"/>'
        '<path d="M24 10L36 15V24C36 31.5 30.8 36.8 24 39C17.2 36.8 12 31.5 12 24V15L24 10Z" fill="#1D4ED8"/>'
        '<path d="M19 24.5L22.5 28L30 20.5" stroke="#34D399" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/>'
        "</svg>"
    ),
}


@lru_cache(maxsize=8)
def asset_data_uri(filename: str) -> str:
    """Read an asset image (webp/png) and cache its base64 data URI."""
    path = ASSETS_DIR / filename
    if not path.exists():
        return ""
    ext = path.suffix.lower().lstrip(".")
    mime = "image/webp" if ext == "webp" else "image/png" if ext == "png" else "image/jpeg"
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def svg_img_tag(svg: str, width: int, height: int, alt: str = "Icon") -> str:
    """Encode inline SVG as a clean single-tag data URI <img> immune to Markdown parsing."""
    encoded = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    return (
        f'<img src="data:image/svg+xml;base64,{encoded}" '
        f'width="{width}" height="{height}" alt="{escape(alt)}" '
        f'style="display:block;flex-shrink:0;" />'
    )


def flatten_html(html: str) -> str:
    """Collapse multi-line HTML into a single zero-indented line so Markdown never creates code blocks."""
    return re.sub(r"\s+", " ", html).strip()


def render_html(html: str, container: Any = None) -> None:
    """Render HTML safely in Streamlit without triggering CommonMark indented code blocks."""
    target = container if container is not None else st
    target.markdown(flatten_html(html), unsafe_allow_html=True)


def ensure_brand_logo(force: bool = False) -> None:
    """Ensure assets/logo.png exists as a fallback if missing."""
    if LOGO_PATH.exists() and not force:
        return
    LOGO_PATH.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGBA", (160, 160), (255, 255, 255, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([12, 12, 148, 148], radius=34, fill=(14, 92, 214, 255))
    draw.rectangle([66, 36, 94, 124], fill=(255, 255, 255, 255))
    draw.rectangle([36, 66, 124, 94], fill=(255, 255, 255, 255))
    buf = BytesIO()
    img.save(buf, format="PNG")
    LOGO_PATH.write_bytes(buf.getvalue())


def _logo_html(size: int = 50) -> str:
    uri = asset_data_uri("logo.webp") or asset_data_uri("logo.png")
    if uri:
        return f'<img src="{uri}" width="{size}" height="{size}" alt="MediFind AI" style="display:block;margin:0 auto;" />'
    return svg_img_tag(PORTAL_SVGS["customer"], size, size, "MediFind AI")


def render_brand_sidebar_header(portal_label: str = "Find • Check • Care", user: Optional[dict[str, Any]] = None) -> None:
    """Render centered MediFind AI logo + tagline at top of sidebar matching reference mockup."""
    logo_tag = _logo_html(50)
    render_html(
        f'<div class="mf-sb-logo-box">'
        f"{logo_tag}"
        f'<div class="mf-sb-title">MediFind AI</div>'
        f'<div class="mf-sb-tagline">Find &bull; Check &bull; Care</div>'
        f"</div>",
        container=st.sidebar,
    )


def render_sidebar_pill_menu(
    nav_items: list[tuple[str, str]],
    active_item: str,
    key_prefix: str,
) -> str:
    """Render icon-aligned clickable sidebar navigation buttons with a blue active pill."""
    selected = active_item
    for item_name, icon in nav_items:
        is_active = item_name == active_item
        if st.sidebar.button(
            f"{icon}  {item_name}",
            key=f"{key_prefix}_{item_name}",
            type="primary" if is_active else "secondary",
            width="stretch",
        ):
            selected = item_name
    return selected


def render_sidebar_footer_art(support_target_key: Optional[str] = None, support_target_page: str = "Profile") -> None:
    """Render 'Need Help? Contact Support' card and 3D pills+leaves illustration at bottom of sidebar."""
    if support_target_key:
        if st.sidebar.button("🎧  Need Help? Contact Support", key=f"sb_help_{support_target_key}", type="secondary", width="stretch"):
            st.session_state[support_target_key] = support_target_page
            st.rerun()
    else:
        render_html(
            '<div class="mf-sb-support-card"><span>🎧</span><span>Need Help?<br/>Contact Support</span></div>',
            container=st.sidebar,
        )
    pills_uri = asset_data_uri("sidebar_pills.webp")
    if pills_uri:
        render_html(
            f'<div class="mf-sb-pills-wrap"><img src="{pills_uri}" width="150" alt="Healthcare Capsules" style="display:block;height:auto;" /></div>',
            container=st.sidebar,
        )


def render_user_topbar(portal_label: str, route_path: str, user: dict[str, Any], alert_count: int = 0) -> None:
    """Render clean top utility strip with portal breadcrumb, bell badge, and circular avatar pill."""
    full_name = str(user.get("full_name", "User")).replace(" [DEMO]", "")
    first_name = full_name.split()[0] if full_name else "User"
    initial = first_name[0].upper() if first_name else "U"
    badge_html = f'<span class="mf-bell-badge">{alert_count}</span>' if alert_count > 0 else ""

    render_html(
        f'<div class="mf-user-strip">'
        f'<span class="mf-portal-crumb">{escape(portal_label)} &middot; <code>{escape(route_path)}</code></span>'
        f'<div class="mf-user-actions">'
        f'<span class="mf-bell-wrap" title="Notifications">🔔{badge_html}</span>'
        f'<span class="mf-avatar-pill"><span class="mf-avatar-circle">{escape(initial)}</span>'
        f'<span class="mf-avatar-name">{escape(first_name)}</span></span>'
        f"</div></div>"
    )


def render_top_brand_bar(active_portal: str, user: Optional[dict[str, Any]] = None) -> None:
    """Render clean top brand bar for landing page and unauthenticated portal screens."""
    portal_names = {
        "home": ("Platform Home", "Three-Sided Healthcare Marketplace"),
        "customer": ("Customer Portal", "Search Medicines, Scan Packs & Reserve"),
        "pharmacy": ("Pharmacy Partner Portal", "Inventory SaaS & ML Demand Forecasting"),
        "admin": ("Admin Control Center", "Central Governance, Approvals & Analytics"),
    }
    p_name, p_desc = portal_names.get(active_portal, ("MediFind AI", "Find • Check • Care"))
    logo_tag = _logo_html(38)
    route_text = "/" if active_portal == "home" else f"/{active_portal}"
    render_html(
        f'<div class="mf-topbar">'
        f'<div class="mf-topbar-left">{logo_tag}'
        f'<div><div class="mf-topbar-brand">MediFind AI <span class="mf-topbar-sep">|</span> '
        f'<span class="mf-topbar-portal">{escape(p_name)}</span></div>'
        f'<div class="mf-topbar-sub">Find &bull; Check &bull; Care &mdash; {escape(p_desc)}</div></div></div>'
        f'<div class="mf-topbar-right"><span class="mf-route-pill">{route_text}</span></div>'
        f"</div>"
    )


def render_soft_hero(
    headline_prefix: str,
    headline_accent: str,
    subtitle: str,
    tone: str = "sky",
    accent_color: str = "green",
    show_doctor: bool = True,
) -> None:
    """Render the signature soft sky-blue/mint hero banner with doctor illustration."""
    tone_cls = "" if tone == "sky" else f" mf-soft-hero-{escape(tone)}"
    accent_cls = "mf-hero-accent-green" if accent_color == "green" else "mf-hero-accent-blue"
    doc_uri = asset_data_uri("hero_doctor.webp")
    art_html = f'<div class="mf-soft-hero-art"><img src="{doc_uri}" alt="MediFind AI Specialist" /></div>' if (show_doctor and doc_uri) else ""

    render_html(
        f'<div class="mf-soft-hero{tone_cls}">'
        f'<div class="mf-soft-hero-text">'
        f'<h1>{escape(headline_prefix)}<br/><span class="{accent_cls}">{escape(headline_accent)}</span></h1>'
        f"<p>{escape(subtitle)}</p>"
        f"</div>{art_html}</div>"
    )


def render_hero_banner(
    title: str,
    subtitle: str,
    badge_text: str = "Find • Check • Care",
    tone: str = "brand",
    show_illustration: bool = True,
) -> None:
    """Render a clean soft-gradient hero banner aligned with the MediFind AI identity."""
    mapped_tone = "pharmacy" if tone == "pharmacy" else "admin" if tone == "admin" else "sky"
    mapped_accent = "blue" if tone == "admin" else "green"
    render_soft_hero(
        headline_prefix=title,
        headline_accent=badge_text,
        subtitle=subtitle,
        tone=mapped_tone,
        accent_color=mapped_accent,
        show_doctor=show_illustration,
    )


def render_pastel_kpis(items: list[dict[str, Any]]) -> None:
    """Render the 4 pastel horizontal stat cards (blue, green, purple, orange)."""
    cols = st.columns(len(items))
    for col, item in zip(cols, items):
        tone = item.get("tone", "blue")
        icon = item.get("icon", "💊")
        with col:
            render_html(
                f'<div class="mf-pkpi mf-pkpi-{escape(tone)}">'
                f'<div class="mf-pkpi-icon">{icon}</div>'
                f'<div><div class="mf-pkpi-val">{escape(str(item["value"]))}</div>'
                f'<div class="mf-pkpi-lbl">{escape(str(item["label"]))}</div></div>'
                f"</div>"
            )


def render_section_header(title: str, subtitle: str = "") -> None:
    """Render a clear section title with subtle divider and high-contrast subtitle."""
    sub_html = f'<p class="mf-section-sub">{escape(subtitle)}</p>' if subtitle else ""
    render_html(f'<div class="mf-section-head"><h2>{escape(title)}</h2>{sub_html}</div>')


def render_kpi_cards(items: list[dict[str, Any]], columns_per_row: int = 4) -> None:
    """Render modern high-contrast KPI metric cards in responsive rows."""
    for start in range(0, len(items), columns_per_row):
        row_items = items[start : start + columns_per_row]
        cols = st.columns(len(row_items))
        for col, item in zip(cols, row_items):
            tone = item.get("tone", "blue")
            hint = item.get("hint", "")
            hint_html = f'<div class="mf-kpi-hint">{escape(str(hint))}</div>' if hint else ""
            with col:
                render_html(
                    f'<div class="mf-kpi mf-kpi-{escape(tone)}">'
                    f'<div class="mf-kpi-label">{escape(str(item["label"]))}</div>'
                    f'<div class="mf-kpi-value">{escape(str(item["value"]))}</div>'
                    f"{hint_html}</div>"
                )


def render_bottom_demo_notice(
    text: str = "Note: Availability should be confirmed with the pharmacy before visiting.",
    badge: str = "Demo Data",
) -> None:
    """Render the full-width soft mint notice strip matching the bottom of the mockup."""
    render_html(
        f'<div class="mf-bottom-notice">'
        f'<div class="mf-bottom-notice-left">'
        f'<span style="display:inline-flex;align-items:center;justify-content:center;width:22px;height:22px;border-radius:50%;background:#10B981;color:#FFFFFF;font-size:0.78rem;font-weight:800;">i</span>'
        f"<span>{escape(text)}</span>"
        f"</div>"
        f'<span class="mf-demo-chip">{escape(badge)}</span>'
        f"</div>"
    )


def status_pill_html(status: str) -> str:
    """Return high-contrast semantic badge HTML for pharmacy/reservation/risk statuses."""
    s = (status or "").strip()
    lower = s.lower()
    if lower in {"approved", "completed", "active", "resolved", "low"}:
        cls = "mf-badge-approved"
    elif lower in {"pending", "in review", "moderate", "ready for pickup"}:
        cls = "mf-badge-pending"
    elif lower in {"accepted", "demo data", "demo prepaid"}:
        cls = "mf-badge-demo"
    else:
        cls = "mf-badge-danger"
    return f'<span class="mf-badge {cls}">{escape(s)}</span>'


def render_callout(message: str, kind: str = "warning", title: str = "") -> None:
    """Render a readable high-contrast medical/platform notice box."""
    cls_map = {
        "warning": "mf-disclaimer",
        "danger": "mf-emergency",
        "info": "mf-callout-info",
        "success": "mf-callout-success",
    }
    cls = cls_map.get(kind, "mf-disclaimer")
    title_html = f"<strong>{escape(title)}:</strong> " if title else ""
    render_html(f'<div class="{cls}">{title_html}{escape(message)}</div>')
