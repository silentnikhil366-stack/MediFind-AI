"""SQLite schema definition and initialization for MediFind AI."""

from pathlib import Path
from typing import Optional

from database.db import transaction

SCHEMA_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS Users (
        user_id INTEGER PRIMARY KEY AUTOINCREMENT,
        full_name TEXT NOT NULL,
        mobile TEXT NOT NULL UNIQUE,
        password_hash TEXT NOT NULL,
        role TEXT NOT NULL CHECK(role IN ('customer', 'pharmacy_owner')),
        is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0, 1)),
        is_demo_data INTEGER NOT NULL DEFAULT 0 CHECK(is_demo_data IN (0, 1)),
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS Admins (
        admin_id INTEGER PRIMARY KEY AUTOINCREMENT,
        admin_code TEXT NOT NULL DEFAULT '',
        full_name TEXT NOT NULL,
        username TEXT NOT NULL UNIQUE,
        mobile TEXT NOT NULL UNIQUE,
        email TEXT NOT NULL DEFAULT '',
        password_hash TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'admin',
        email_verified INTEGER NOT NULL DEFAULT 0 CHECK(email_verified IN (0, 1)),
        phone_verified INTEGER NOT NULL DEFAULT 0 CHECK(phone_verified IN (0, 1)),
        approval_status TEXT NOT NULL DEFAULT 'Approved' CHECK(approval_status IN ('Pending Approval', 'Approved', 'Rejected')),
        invited_by_admin_id INTEGER,
        is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0, 1)),
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        last_login_at TEXT
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS Admin_Invitations (
        invitation_id INTEGER PRIMARY KEY AUTOINCREMENT,
        code_hash TEXT NOT NULL UNIQUE,
        invited_email TEXT NOT NULL,
        target_role TEXT NOT NULL DEFAULT 'admin' CHECK(target_role IN ('admin', 'super_admin')),
        created_by_admin_id INTEGER REFERENCES Admins(admin_id) ON DELETE SET NULL,
        is_used INTEGER NOT NULL DEFAULT 0 CHECK(is_used IN (0, 1)),
        used_by_admin_id INTEGER REFERENCES Admins(admin_id) ON DELETE SET NULL,
        expires_epoch INTEGER NOT NULL,
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS Admin_Registration_OTPs (
        reg_otp_id INTEGER PRIMARY KEY AUTOINCREMENT,
        channel TEXT NOT NULL CHECK(channel IN ('email', 'phone')),
        target_value TEXT NOT NULL,
        otp_salt TEXT NOT NULL,
        otp_hash TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0,
        max_attempts INTEGER NOT NULL DEFAULT 5,
        is_verified INTEGER NOT NULL DEFAULT 0 CHECK(is_verified IN (0, 1)),
        is_consumed INTEGER NOT NULL DEFAULT 0 CHECK(is_consumed IN (0, 1)),
        status TEXT NOT NULL DEFAULT 'Active' CHECK(status IN ('Active', 'Verified', 'Consumed', 'Expired', 'Locked', 'Superseded')),
        created_epoch INTEGER NOT NULL,
        resend_after_epoch INTEGER NOT NULL,
        expires_epoch INTEGER NOT NULL,
        verified_epoch INTEGER
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS Admin_OTP_Challenges (
        challenge_id INTEGER PRIMARY KEY AUTOINCREMENT,
        admin_id INTEGER NOT NULL REFERENCES Admins(admin_id) ON DELETE CASCADE,
        purpose TEXT NOT NULL CHECK(purpose IN ('login', 'password_reset')),
        phone_e164 TEXT NOT NULL,
        email TEXT NOT NULL,
        otp_salt TEXT NOT NULL,
        otp_hash TEXT NOT NULL,
        sms_status TEXT NOT NULL DEFAULT 'pending',
        email_status TEXT NOT NULL DEFAULT 'pending',
        attempts INTEGER NOT NULL DEFAULT 0,
        max_attempts INTEGER NOT NULL DEFAULT 5,
        is_verified INTEGER NOT NULL DEFAULT 0 CHECK(is_verified IN (0, 1)),
        is_consumed INTEGER NOT NULL DEFAULT 0 CHECK(is_consumed IN (0, 1)),
        status TEXT NOT NULL DEFAULT 'Active' CHECK(status IN ('Active', 'Verified', 'Consumed', 'Expired', 'Locked', 'Superseded')),
        created_epoch INTEGER NOT NULL,
        resend_after_epoch INTEGER NOT NULL,
        expires_epoch INTEGER NOT NULL,
        verified_epoch INTEGER
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS Admin_Sessions (
        session_id INTEGER PRIMARY KEY AUTOINCREMENT,
        jti TEXT NOT NULL UNIQUE,
        admin_id INTEGER NOT NULL REFERENCES Admins(admin_id) ON DELETE CASCADE,
        expires_epoch INTEGER NOT NULL,
        is_revoked INTEGER NOT NULL DEFAULT 0 CHECK(is_revoked IN (0, 1)),
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        revoked_at TEXT
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS Auth_Rate_Limits (
        rate_id INTEGER PRIMARY KEY AUTOINCREMENT,
        bucket_key TEXT NOT NULL,
        created_epoch INTEGER NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS Pharmacy_Owner (
        owner_profile_id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL UNIQUE REFERENCES Users(user_id) ON DELETE CASCADE,
        full_name TEXT NOT NULL,
        mobile TEXT NOT NULL,
        email TEXT NOT NULL DEFAULT '',
        license_number TEXT NOT NULL DEFAULT '',
        gstin TEXT NOT NULL DEFAULT '',
        is_demo_data INTEGER NOT NULL DEFAULT 0 CHECK(is_demo_data IN (0, 1)),
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS Pharmacies (
        pharmacy_id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner_id INTEGER NOT NULL REFERENCES Users(user_id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        address TEXT NOT NULL,
        city TEXT NOT NULL DEFAULT 'Bengaluru',
        contact_number TEXT NOT NULL,
        latitude REAL NOT NULL,
        longitude REAL NOT NULL,
        status TEXT NOT NULL DEFAULT 'Pending' CHECK(status IN ('Pending', 'Approved', 'Rejected', 'Suspended')),
        is_demo_data INTEGER NOT NULL DEFAULT 0 CHECK(is_demo_data IN (0, 1)),
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS Medicines (
        medicine_id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        kannada_name TEXT NOT NULL DEFAULT '',
        aliases TEXT NOT NULL DEFAULT '',
        strength TEXT NOT NULL,
        dosage_form TEXT NOT NULL,
        manufacturer TEXT NOT NULL DEFAULT '',
        category TEXT NOT NULL DEFAULT 'General',
        description TEXT NOT NULL DEFAULT '',
        image_path TEXT NOT NULL DEFAULT '',
        requires_prescription INTEGER NOT NULL DEFAULT 0 CHECK(requires_prescription IN (0, 1)),
        is_demo_data INTEGER NOT NULL DEFAULT 0 CHECK(is_demo_data IN (0, 1)),
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        UNIQUE(name, strength, dosage_form)
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS Suppliers (
        supplier_id INTEGER PRIMARY KEY AUTOINCREMENT,
        pharmacy_id INTEGER NOT NULL REFERENCES Pharmacies(pharmacy_id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        contact_person TEXT NOT NULL DEFAULT '',
        phone TEXT NOT NULL DEFAULT '',
        email TEXT NOT NULL DEFAULT '',
        address TEXT NOT NULL DEFAULT '',
        is_demo_data INTEGER NOT NULL DEFAULT 0 CHECK(is_demo_data IN (0, 1)),
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS Inventory (
        inventory_id INTEGER PRIMARY KEY AUTOINCREMENT,
        pharmacy_id INTEGER NOT NULL REFERENCES Pharmacies(pharmacy_id) ON DELETE CASCADE,
        medicine_id INTEGER NOT NULL REFERENCES Medicines(medicine_id) ON DELETE CASCADE,
        batch_number TEXT NOT NULL DEFAULT '',
        expiry_date TEXT NOT NULL,
        quantity INTEGER NOT NULL CHECK(quantity >= 0),
        purchase_price REAL NOT NULL DEFAULT 0 CHECK(purchase_price >= 0),
        price REAL NOT NULL CHECK(price >= 0),
        min_stock_level INTEGER NOT NULL DEFAULT 10 CHECK(min_stock_level >= 0),
        is_demo_data INTEGER NOT NULL DEFAULT 0 CHECK(is_demo_data IN (0, 1)),
        updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        UNIQUE(pharmacy_id, medicine_id, batch_number)
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS Sales (
        sale_id INTEGER PRIMARY KEY AUTOINCREMENT,
        invoice_number TEXT NOT NULL DEFAULT '',
        pharmacy_id INTEGER NOT NULL REFERENCES Pharmacies(pharmacy_id) ON DELETE CASCADE,
        inventory_id INTEGER NOT NULL REFERENCES Inventory(inventory_id) ON DELETE CASCADE,
        medicine_id INTEGER NOT NULL REFERENCES Medicines(medicine_id) ON DELETE CASCADE,
        quantity_sold INTEGER NOT NULL CHECK(quantity_sold > 0),
        unit_price REAL NOT NULL CHECK(unit_price >= 0),
        discount_percent REAL NOT NULL DEFAULT 0 CHECK(discount_percent >= 0),
        discount_amount REAL NOT NULL DEFAULT 0 CHECK(discount_amount >= 0),
        net_amount REAL NOT NULL DEFAULT 0 CHECK(net_amount >= 0),
        total_amount REAL NOT NULL CHECK(total_amount >= 0),
        customer_name TEXT NOT NULL DEFAULT 'Walk-In Customer',
        authorized_by TEXT NOT NULL DEFAULT '',
        sale_date TEXT NOT NULL,
        recorded_by INTEGER REFERENCES Users(user_id) ON DELETE SET NULL,
        is_demo_data INTEGER NOT NULL DEFAULT 0 CHECK(is_demo_data IN (0, 1)),
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS Sales_Details (
        detail_id INTEGER PRIMARY KEY AUTOINCREMENT,
        sale_id INTEGER NOT NULL REFERENCES Sales(sale_id) ON DELETE CASCADE,
        inventory_id INTEGER NOT NULL REFERENCES Inventory(inventory_id) ON DELETE CASCADE,
        medicine_id INTEGER NOT NULL REFERENCES Medicines(medicine_id) ON DELETE CASCADE,
        medicine_label TEXT NOT NULL,
        batch_number TEXT NOT NULL DEFAULT '',
        quantity INTEGER NOT NULL CHECK(quantity > 0),
        unit_price REAL NOT NULL CHECK(unit_price >= 0),
        line_total REAL NOT NULL CHECK(line_total >= 0)
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS Stock_History (
        history_id INTEGER PRIMARY KEY AUTOINCREMENT,
        pharmacy_id INTEGER NOT NULL REFERENCES Pharmacies(pharmacy_id) ON DELETE CASCADE,
        inventory_id INTEGER REFERENCES Inventory(inventory_id) ON DELETE SET NULL,
        medicine_id INTEGER NOT NULL REFERENCES Medicines(medicine_id) ON DELETE CASCADE,
        change_type TEXT NOT NULL,
        quantity_change INTEGER NOT NULL,
        quantity_before INTEGER NOT NULL,
        quantity_after INTEGER NOT NULL,
        reference_note TEXT NOT NULL DEFAULT '',
        actor_id INTEGER,
        actor_name TEXT NOT NULL DEFAULT 'System',
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS Purchase_Orders (
        po_id INTEGER PRIMARY KEY AUTOINCREMENT,
        pharmacy_id INTEGER NOT NULL REFERENCES Pharmacies(pharmacy_id) ON DELETE CASCADE,
        supplier_id INTEGER REFERENCES Suppliers(supplier_id) ON DELETE SET NULL,
        inventory_id INTEGER REFERENCES Inventory(inventory_id) ON DELETE SET NULL,
        medicine_id INTEGER NOT NULL REFERENCES Medicines(medicine_id) ON DELETE CASCADE,
        batch_number TEXT NOT NULL DEFAULT '',
        expiry_date TEXT NOT NULL,
        ordered_qty INTEGER NOT NULL CHECK(ordered_qty > 0),
        unit_cost REAL NOT NULL CHECK(unit_cost >= 0),
        total_cost REAL NOT NULL CHECK(total_cost >= 0),
        status TEXT NOT NULL DEFAULT 'Received' CHECK(status IN ('Pending', 'Received', 'Cancelled')),
        notes TEXT NOT NULL DEFAULT '',
        created_by INTEGER REFERENCES Users(user_id) ON DELETE SET NULL,
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        received_at TEXT
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS Reservations (
        reservation_id INTEGER PRIMARY KEY AUTOINCREMENT,
        customer_id INTEGER NOT NULL REFERENCES Users(user_id) ON DELETE CASCADE,
        pharmacy_id INTEGER NOT NULL REFERENCES Pharmacies(pharmacy_id) ON DELETE CASCADE,
        status TEXT NOT NULL DEFAULT 'Pending' CHECK(status IN ('Pending', 'Accepted', 'Rejected', 'Ready for Pickup', 'Completed', 'Cancelled')),
        prepayment_status TEXT NOT NULL DEFAULT 'Unpaid' CHECK(prepayment_status IN ('Unpaid', 'Demo Prepaid')),
        prepayment_ref TEXT NOT NULL DEFAULT '',
        total_amount REAL NOT NULL DEFAULT 0 CHECK(total_amount >= 0),
        notes TEXT NOT NULL DEFAULT '',
        is_demo_data INTEGER NOT NULL DEFAULT 0 CHECK(is_demo_data IN (0, 1)),
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS Reservation_Items (
        item_id INTEGER PRIMARY KEY AUTOINCREMENT,
        reservation_id INTEGER NOT NULL REFERENCES Reservations(reservation_id) ON DELETE CASCADE,
        inventory_id INTEGER NOT NULL REFERENCES Inventory(inventory_id) ON DELETE CASCADE,
        medicine_id INTEGER NOT NULL REFERENCES Medicines(medicine_id) ON DELETE CASCADE,
        quantity INTEGER NOT NULL CHECK(quantity > 0),
        unit_price REAL NOT NULL CHECK(unit_price >= 0)
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS Activity_Logs (
        log_id INTEGER PRIMARY KEY AUTOINCREMENT,
        actor_id INTEGER,
        actor_role TEXT NOT NULL CHECK(actor_role IN ('customer', 'pharmacy_owner', 'admin', 'system')),
        actor_name TEXT NOT NULL,
        pharmacy_id INTEGER REFERENCES Pharmacies(pharmacy_id) ON DELETE SET NULL,
        activity_type TEXT NOT NULL,
        description TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS Complaints (
        complaint_id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES Users(user_id) ON DELETE CASCADE,
        pharmacy_id INTEGER REFERENCES Pharmacies(pharmacy_id) ON DELETE SET NULL,
        subject TEXT NOT NULL,
        description TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'Open' CHECK(status IN ('Open', 'In Review', 'Resolved', 'Dismissed')),
        admin_notes TEXT NOT NULL DEFAULT '',
        is_demo_data INTEGER NOT NULL DEFAULT 0 CHECK(is_demo_data IN (0, 1)),
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS Medicine_Search_Logs (
        search_id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER REFERENCES Users(user_id) ON DELETE SET NULL,
        query_text TEXT NOT NULL,
        normalized_query TEXT NOT NULL,
        matched_medicine_id INTEGER REFERENCES Medicines(medicine_id) ON DELETE SET NULL,
        search_language TEXT NOT NULL DEFAULT 'en',
        result_count INTEGER NOT NULL DEFAULT 0,
        is_demo_data INTEGER NOT NULL DEFAULT 0 CHECK(is_demo_data IN (0, 1)),
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_pharmacies_status ON Pharmacies(status);",
    "CREATE INDEX IF NOT EXISTS idx_inventory_pharmacy ON Inventory(pharmacy_id);",
    "CREATE INDEX IF NOT EXISTS idx_inventory_medicine ON Inventory(medicine_id);",
    "CREATE INDEX IF NOT EXISTS idx_sales_pharmacy_date ON Sales(pharmacy_id, sale_date);",
    "CREATE INDEX IF NOT EXISTS idx_reservations_customer ON Reservations(customer_id);",
    "CREATE INDEX IF NOT EXISTS idx_reservations_pharmacy ON Reservations(pharmacy_id);",
    "CREATE INDEX IF NOT EXISTS idx_activity_created ON Activity_Logs(created_at);",
    "CREATE INDEX IF NOT EXISTS idx_search_logs_created ON Medicine_Search_Logs(created_at);",
    "CREATE INDEX IF NOT EXISTS idx_admin_otp_admin_purpose ON Admin_OTP_Challenges(admin_id, purpose, status);",
    "CREATE INDEX IF NOT EXISTS idx_admin_reg_otp_target ON Admin_Registration_OTPs(channel, target_value, status);",
    "CREATE INDEX IF NOT EXISTS idx_admin_sessions_jti ON Admin_Sessions(jti);",
    "CREATE INDEX IF NOT EXISTS idx_rate_limit_bucket ON Auth_Rate_Limits(bucket_key, created_epoch);",
    "CREATE INDEX IF NOT EXISTS idx_stock_history_pharmacy ON Stock_History(pharmacy_id, created_at);",
    "CREATE INDEX IF NOT EXISTS idx_purchase_orders_pharmacy ON Purchase_Orders(pharmacy_id, created_at);",
    "CREATE INDEX IF NOT EXISTS idx_suppliers_pharmacy ON Suppliers(pharmacy_id);",
    "CREATE INDEX IF NOT EXISTS idx_sales_details_sale ON Sales_Details(sale_id);",
]


def init_db(db_path: Optional[str | Path] = None) -> None:
    """Create all database tables and indexes if they do not exist, and run safe migrations."""
    with transaction(db_path) as conn:
        for statement in SCHEMA_STATEMENTS:
            conn.execute(statement)

        # Safe migrations for existing Admins table columns
        admin_cols = {row["name"] for row in conn.execute("PRAGMA table_info(Admins)").fetchall()}
        migrations = [
            ("email", "ALTER TABLE Admins ADD COLUMN email TEXT NOT NULL DEFAULT '';"),
            ("admin_code", "ALTER TABLE Admins ADD COLUMN admin_code TEXT NOT NULL DEFAULT '';"),
            ("role", "ALTER TABLE Admins ADD COLUMN role TEXT NOT NULL DEFAULT 'admin';"),
            ("email_verified", "ALTER TABLE Admins ADD COLUMN email_verified INTEGER NOT NULL DEFAULT 0;"),
            ("phone_verified", "ALTER TABLE Admins ADD COLUMN phone_verified INTEGER NOT NULL DEFAULT 0;"),
            ("approval_status", "ALTER TABLE Admins ADD COLUMN approval_status TEXT NOT NULL DEFAULT 'Approved';"),
            ("invited_by_admin_id", "ALTER TABLE Admins ADD COLUMN invited_by_admin_id INTEGER;"),
        ]
        for col_name, alter_sql in migrations:
            if col_name not in admin_cols:
                conn.execute(alter_sql)
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_admins_email_unique ON Admins(email) WHERE email <> '';")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_admins_code_unique ON Admins(admin_code) WHERE admin_code <> '';")

        # Safe migrations for Medicines, Inventory, and Sales columns
        med_cols = {row["name"] for row in conn.execute("PRAGMA table_info(Medicines)").fetchall()}
        for col_name, sql in (
            ("description", "ALTER TABLE Medicines ADD COLUMN description TEXT NOT NULL DEFAULT '';"),
            ("image_path", "ALTER TABLE Medicines ADD COLUMN image_path TEXT NOT NULL DEFAULT '';"),
        ):
            if col_name not in med_cols:
                conn.execute(sql)

        inv_cols = {row["name"] for row in conn.execute("PRAGMA table_info(Inventory)").fetchall()}
        if "purchase_price" not in inv_cols:
            conn.execute("ALTER TABLE Inventory ADD COLUMN purchase_price REAL NOT NULL DEFAULT 0;")

        sales_cols = {row["name"] for row in conn.execute("PRAGMA table_info(Sales)").fetchall()}
        for col_name, sql in (
            ("invoice_number", "ALTER TABLE Sales ADD COLUMN invoice_number TEXT NOT NULL DEFAULT '';"),
            ("discount_percent", "ALTER TABLE Sales ADD COLUMN discount_percent REAL NOT NULL DEFAULT 0;"),
            ("discount_amount", "ALTER TABLE Sales ADD COLUMN discount_amount REAL NOT NULL DEFAULT 0;"),
            ("net_amount", "ALTER TABLE Sales ADD COLUMN net_amount REAL NOT NULL DEFAULT 0;"),
            ("customer_name", "ALTER TABLE Sales ADD COLUMN customer_name TEXT NOT NULL DEFAULT 'Walk-In Customer';"),
            ("authorized_by", "ALTER TABLE Sales ADD COLUMN authorized_by TEXT NOT NULL DEFAULT '';"),
        ):
            if col_name not in sales_cols:
                conn.execute(sql)
