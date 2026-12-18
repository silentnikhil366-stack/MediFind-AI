"""HTTP client connecting the Admin Portal frontend to the Backend REST API."""

from typing import Any, Optional

from authentication.api_client import api_request


def admin_api_request(
    method: str,
    path: str,
    payload: Optional[dict[str, Any]] = None,
    jwt_token: str = "",
) -> tuple[int, dict[str, Any]]:
    """Forward Admin API requests via centralized API client."""
    return api_request(method=method, path=path, payload=payload, jwt_token=jwt_token)
