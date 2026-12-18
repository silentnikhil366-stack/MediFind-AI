"""Non-destructive migration utility to copy existing SQLite data into MySQL."""

from pathlib import Path
import sqlite3
from typing import Any, Optional

from database.db import get_db_path, get_mysql_connection, validate_db_connection
from database.schema import init_db

TABLES_IN_DEPENDENCY_ORDER = [
    "Users",
    "Admins",
    "Admin_Invitations",
    "Admin_Registration_OTPs",
    "Admin_OTP_Challenges",
    "Admin_Sessions",
    "Auth_Rate_Limits",
    "Pharmacy_Owner",
    "Pharmacies",
    "Medicines",
    "Suppliers",
    "Inventory",
    "Sales",
    "Sales_Details",
    "Stock_History",
    "Purchase_Orders",
    "Reservations",
    "Reservation_Items",
    "Activity_Logs",
    "Complaints",
    "Medicine_Search_Logs",
    "AI_Stock_Predictions",
]


def migrate_sqlite_to_mysql(sqlite_path: Optional[str | Path] = None) -> dict[str, Any]:
    """Copy existing rows from SQLite into MySQL non-destructively (never deletes SQLite data)."""
    status = validate_db_connection()
    if status.get("backend") != "mysql" or not status.get("connected"):
        return {"ok": False, "error": status.get("error", "MySQL connection not configured."), "copied": {}}

    src_path = get_db_path(sqlite_path)
    if not src_path.is_file():
        return {"ok": False, "error": f"Source SQLite file not found: {src_path}", "copied": {}}

    init_db()  # Ensure MySQL schema exists

    src = sqlite3.connect(str(src_path))
    src.row_factory = sqlite3.Row
    copied: dict[str, int] = {}

    try:
        existing_sqlite_tables = {
            r["name"] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        mysql_conn = get_mysql_connection()
        try:
            mysql_conn._conn.begin()
            mysql_conn.execute("SET FOREIGN_KEY_CHECKS = 0")
            for table in TABLES_IN_DEPENDENCY_ORDER:
                if table not in existing_sqlite_tables:
                    continue
                rows = [dict(r) for r in src.execute(f"SELECT * FROM {table}").fetchall()]
                if not rows:
                    copied[table] = 0
                    continue
                mysql_cols = {
                    r["COLUMN_NAME"]
                    for r in mysql_conn.execute(
                        "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = ?",
                        (table,),
                    ).fetchall()
                }
                cols = [c for c in rows[0].keys() if c in mysql_cols]
                if not cols:
                    continue
                placeholders = ", ".join("?" for _ in cols)
                col_list = ", ".join(cols)
                sql = f"INSERT IGNORE INTO {table} ({col_list}) VALUES ({placeholders})"
                inserted = 0
                for row in rows:
                    cur = mysql_conn.execute(sql, tuple(row[c] for c in cols))
                    inserted += max(0, cur.rowcount)
                copied[table] = inserted
            mysql_conn.execute("SET FOREIGN_KEY_CHECKS = 1")
            mysql_conn.commit()
        except Exception as exc:
            mysql_conn.rollback()
            return {"ok": False, "error": f"Migration failed cleanly (rolled back): {exc}", "copied": copied}
        finally:
            mysql_conn.close()
    finally:
        src.close()

    return {"ok": True, "source": str(src_path), "copied": copied}


if __name__ == "__main__":
    import json

    result = migrate_sqlite_to_mysql()
    print(json.dumps(result, indent=2))
