"""Shared formatting, activity logging, and export helpers."""

from datetime import datetime
from io import BytesIO
import re
from typing import Any, Optional

import pandas as pd

from database.db import execute_query

SENSITIVE_PATTERNS = [
    re.compile(r"(password|passwd|pwd|otp)\s*[:=]\s*\S+", re.IGNORECASE),
]


def sanitize_log_text(text: str) -> str:
    """Ensure passwords or OTP tokens never appear in activity log descriptions."""
    cleaned = text or ""
    for pattern in SENSITIVE_PATTERNS:
        cleaned = pattern.sub(r"\1=[REDACTED]", cleaned)
    return cleaned


def log_activity(
    actor_id: Optional[int],
    actor_role: str,
    actor_name: str,
    activity_type: str,
    description: str,
    pharmacy_id: Optional[int] = None,
    db_path: Optional[str] = None,
) -> int:
    """Persist an audited platform activity event safely without credentials."""
    safe_role = actor_role if actor_role in ("customer", "pharmacy_owner", "admin", "system") else "system"
    safe_desc = sanitize_log_text(description)
    return execute_query(
        """
        INSERT INTO Activity_Logs (actor_id, actor_role, actor_name, pharmacy_id, activity_type, description)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (actor_id, safe_role, actor_name, pharmacy_id, activity_type, safe_desc),
        db_path=db_path,
    )


def format_inr(amount: float) -> str:
    """Format a numeric rupee amount cleanly."""
    try:
        return f"₹{float(amount):,.2f}"
    except (TypeError, ValueError):
        return "₹0.00"


def format_medicine_label(name: str, strength: str, dosage_form: str) -> str:
    """Create a canonical medicine display label preserving distinct strength and form."""
    parts = [p.strip() for p in (name, strength, dosage_form) if p and p.strip()]
    return " · ".join(parts)


def format_timestamp_short(ts_str: Optional[str]) -> str:
    """Format ISO timestamp strings into concise readable form."""
    if not ts_str:
        return "N/A"
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(ts_str[:19], fmt)
            return dt.strftime("%d %b %Y, %I:%M %p") if len(ts_str) > 10 else dt.strftime("%d %b %Y")
        except ValueError:
            continue
    return ts_str


def dataframe_to_csv_bytes(df: pd.DataFrame) -> bytes:
    """Serialize a Pandas DataFrame to UTF-8 CSV bytes."""
    return df.to_csv(index=False).encode("utf-8-sig")


def dataframe_to_excel_bytes(df: pd.DataFrame, sheet_name: str = "Report") -> bytes:
    """Serialize a Pandas DataFrame to in-memory Excel (.xlsx) bytes."""
    buffer = BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name=sheet_name[:31])
    buffer.seek(0)
    return buffer.getvalue()


def multi_sheet_excel_bytes(sheets: dict[str, pd.DataFrame]) -> bytes:
    """Serialize multiple labeled DataFrames into a single Excel (.xlsx) workbook."""
    buffer = BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        for raw_name, df in sheets.items():
            clean_name = "".join(ch if ch not in r"[]:*?/\\" else "_" for ch in str(raw_name)).strip()[:31] or "Sheet"
            out_df = df if not df.empty else pd.DataFrame([{"Notice": "No records recorded yet."}])
            out_df.to_excel(writer, index=False, sheet_name=clean_name)
    buffer.seek(0)
    return buffer.getvalue()
