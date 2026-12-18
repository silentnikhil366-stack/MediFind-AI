"""Centralized HTTP / in-process ASGI client connecting the Streamlit frontend to backend REST APIs."""

from typing import Any, Optional

import requests

from utils.config import get_api_base_url


def api_request(
    method: str,
    path: str,
    payload: Optional[dict[str, Any]] = None,
    jwt_token: str = "",
) -> tuple[int, dict[str, Any]]:
    """Send request to configured backend REST API (or in-process ASGI fallback when offline)."""
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if jwt_token:
        headers["Authorization"] = f"Bearer {jwt_token}"

    base_url = get_api_base_url()
    url = f"{base_url}{path}"
    try:
        resp = requests.request(
            method=method.upper(),
            url=url,
            json=payload if method.upper() not in ("GET", "HEAD") else None,
            headers=headers,
            timeout=15,
        )
        try:
            data = resp.json()
        except Exception:
            data = {"message": resp.text}
        return resp.status_code, data
    except requests.exceptions.RequestException:
        from backend.admin_api import call_admin_api_inprocess

        status_code, _, data = call_admin_api_inprocess(
            method=method,
            path=path,
            payload=payload,
            headers=headers,
        )
        return status_code, data
