"""MediFind AI — Multi-Portal Entrypoint (/, /customer, /pharmacy, /admin)."""

from pathlib import Path

import streamlit as st

from database.db import DatabaseConnectionError, validate_db_connection
from database.sample_data import seed_demo_data
from database.schema import init_db
from utils.ui_components import ensure_brand_logo, render_callout

BASE_DIR = Path(__file__).resolve().parent
CSS_PATH = BASE_DIR / "assets" / "styles.css"


def inject_custom_css() -> None:
    """Load the MediFind AI healthcare stylesheet via st.html without extra layout spacing."""
    if CSS_PATH.exists():
        st.html(CSS_PATH)


def init_application() -> None:
    """Validate database connectivity, initialize schema & seed data, brand logo, and global CSS."""
    ensure_brand_logo()
    inject_custom_css()
    db_info = validate_db_connection()
    if not db_info.get("connected"):
        render_callout(
            f"Primary database ({str(db_info.get('backend', 'mysql')).upper()}) connection failed: {db_info.get('error', 'Unknown error')}",
            kind="danger",
            title="Database Connection Error",
        )
        st.info(
            "Configure `DB_BACKEND`, `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD`, and `MYSQL_DATABASE` "
            "inside `.env`, ensure your MySQL server is running, and refresh the page."
        )
        st.stop()
    try:
        init_db()
        seed_demo_data()
    except DatabaseConnectionError as exc:
        st.error(str(exc))
        st.stop()


def main() -> None:
    """Configure MediFind AI multi-portal navigation and run the active portal."""
    st.set_page_config(
        page_title="MediFind AI — Find • Check • Care",
        page_icon="💊",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    init_application()

    home_page = st.Page("portals/home.py", title="MediFind AI — Home", icon="🏥", url_path="home", default=True)
    customer_page = st.Page("portals/customer.py", title="Customer Portal — MediFind AI", icon="🛒", url_path="customer")
    pharmacy_page = st.Page("portals/pharmacy.py", title="Pharmacy Portal — MediFind AI", icon="💊", url_path="pharmacy")
    admin_page = st.Page("portals/admin.py", title="Admin Portal — MediFind AI", icon="🛡️", url_path="admin")

    active_page = st.navigation(
        [home_page, customer_page, pharmacy_page, admin_page],
        position="hidden",
    )
    active_page.run()


if __name__ == "__main__":
    main()
