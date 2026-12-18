"""SQLite schema definition and initialization for MediFind AI."""

from pathlib import Path
from typing import Optional

from database.db import get_active_db_backend, transaction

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
        pincode TEXT NOT NULL DEFAULT '',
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
        deposit_paid REAL NOT NULL DEFAULT 0 CHECK(deposit_paid >= 0),
        remaining_amount REAL NOT NULL DEFAULT 0 CHECK(remaining_amount >= 0),
        pickup_time TEXT NOT NULL DEFAULT '',
        owner_payment_number TEXT NOT NULL DEFAULT '',
        forfeit_on_late INTEGER NOT NULL DEFAULT 1 CHECK(forfeit_on_late IN (0, 1)),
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
    """
    CREATE TABLE IF NOT EXISTS AI_Stock_Predictions (
        prediction_id INTEGER PRIMARY KEY AUTOINCREMENT,
        pharmacy_id INTEGER NOT NULL REFERENCES Pharmacies(pharmacy_id) ON DELETE CASCADE,
        inventory_id INTEGER NOT NULL UNIQUE REFERENCES Inventory(inventory_id) ON DELETE CASCADE,
        medicine_id INTEGER NOT NULL REFERENCES Medicines(medicine_id) ON DELETE CASCADE,
        medicine_name TEXT NOT NULL,
        category TEXT NOT NULL DEFAULT 'General',
        current_stock INTEGER NOT NULL DEFAULT 0,
        min_stock_level INTEGER NOT NULL DEFAULT 10,
        avg_daily_sales REAL NOT NULL DEFAULT 0,
        predicted_7d_demand REAL NOT NULL DEFAULT 0,
        predicted_14d_demand REAL NOT NULL DEFAULT 0,
        days_until_stockout REAL NOT NULL DEFAULT 999,
        estimated_stockout_date TEXT NOT NULL DEFAULT '',
        risk_level TEXT NOT NULL DEFAULT 'Low',
        recommended_purchase_qty INTEGER NOT NULL DEFAULT 0,
        seasonal_demand_tag TEXT NOT NULL DEFAULT '',
        seasonal_insight TEXT NOT NULL DEFAULT '',
        model_method TEXT NOT NULL DEFAULT 'DEMO ESTIMATE',
        is_demo_estimate INTEGER NOT NULL DEFAULT 1 CHECK(is_demo_estimate IN (0, 1)),
        explanation TEXT NOT NULL DEFAULT '',
        generated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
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
    "CREATE INDEX IF NOT EXISTS idx_ai_pred_pharmacy ON AI_Stock_Predictions(pharmacy_id, risk_level);",
    """
    CREATE TABLE IF NOT EXISTS User_Location_Sessions (
        location_id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER UNIQUE REFERENCES Users(user_id) ON DELETE CASCADE,
        permission_granted INTEGER NOT NULL CHECK(permission_granted IN (0, 1)),
        latitude REAL NOT NULL,
        longitude REAL NOT NULL,
        accuracy_meters REAL NOT NULL DEFAULT 0,
        source TEXT NOT NULL DEFAULT 'gps',
        area_label TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
    );
    """,
]


MYSQL_SCHEMA_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS Users (
        user_id INT AUTO_INCREMENT PRIMARY KEY,
        full_name VARCHAR(200) NOT NULL,
        mobile VARCHAR(20) NOT NULL UNIQUE,
        password_hash VARCHAR(255) NOT NULL,
        role VARCHAR(32) NOT NULL CHECK (role IN ('customer', 'pharmacy_owner')),
        is_active TINYINT(1) NOT NULL DEFAULT 1,
        is_demo_data TINYINT(1) NOT NULL DEFAULT 0,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS Admins (
        admin_id INT AUTO_INCREMENT PRIMARY KEY,
        admin_code VARCHAR(64) NOT NULL DEFAULT '',
        full_name VARCHAR(200) NOT NULL,
        username VARCHAR(120) NOT NULL UNIQUE,
        mobile VARCHAR(20) NOT NULL UNIQUE,
        email VARCHAR(190) NOT NULL DEFAULT '',
        password_hash VARCHAR(255) NOT NULL,
        role VARCHAR(32) NOT NULL DEFAULT 'admin',
        email_verified TINYINT(1) NOT NULL DEFAULT 0,
        phone_verified TINYINT(1) NOT NULL DEFAULT 0,
        approval_status VARCHAR(32) NOT NULL DEFAULT 'Approved',
        invited_by_admin_id INT NULL,
        is_active TINYINT(1) NOT NULL DEFAULT 1,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        last_login_at DATETIME NULL,
        INDEX idx_admins_email (email),
        INDEX idx_admins_code (admin_code)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS Admin_Invitations (
        invitation_id INT AUTO_INCREMENT PRIMARY KEY,
        code_hash VARCHAR(128) NOT NULL UNIQUE,
        invited_email VARCHAR(190) NOT NULL,
        target_role VARCHAR(32) NOT NULL DEFAULT 'admin',
        created_by_admin_id INT NULL,
        is_used TINYINT(1) NOT NULL DEFAULT 0,
        used_by_admin_id INT NULL,
        expires_epoch BIGINT NOT NULL,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        CONSTRAINT fk_inv_creator FOREIGN KEY (created_by_admin_id) REFERENCES Admins(admin_id) ON DELETE SET NULL,
        CONSTRAINT fk_inv_used_by FOREIGN KEY (used_by_admin_id) REFERENCES Admins(admin_id) ON DELETE SET NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS Admin_Registration_OTPs (
        reg_otp_id INT AUTO_INCREMENT PRIMARY KEY,
        channel VARCHAR(16) NOT NULL,
        target_value VARCHAR(190) NOT NULL,
        otp_salt VARCHAR(64) NOT NULL,
        otp_hash VARCHAR(128) NOT NULL,
        attempts INT NOT NULL DEFAULT 0,
        max_attempts INT NOT NULL DEFAULT 5,
        is_verified TINYINT(1) NOT NULL DEFAULT 0,
        is_consumed TINYINT(1) NOT NULL DEFAULT 0,
        status VARCHAR(32) NOT NULL DEFAULT 'Active',
        created_epoch BIGINT NOT NULL,
        resend_after_epoch BIGINT NOT NULL,
        expires_epoch BIGINT NOT NULL,
        verified_epoch BIGINT NULL,
        INDEX idx_admin_reg_otp_target (channel, target_value, status)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS Admin_OTP_Challenges (
        challenge_id INT AUTO_INCREMENT PRIMARY KEY,
        admin_id INT NOT NULL,
        purpose VARCHAR(32) NOT NULL,
        phone_e164 VARCHAR(24) NOT NULL,
        email VARCHAR(190) NOT NULL,
        otp_salt VARCHAR(64) NOT NULL,
        otp_hash VARCHAR(128) NOT NULL,
        sms_status VARCHAR(32) NOT NULL DEFAULT 'pending',
        email_status VARCHAR(32) NOT NULL DEFAULT 'pending',
        attempts INT NOT NULL DEFAULT 0,
        max_attempts INT NOT NULL DEFAULT 5,
        is_verified TINYINT(1) NOT NULL DEFAULT 0,
        is_consumed TINYINT(1) NOT NULL DEFAULT 0,
        status VARCHAR(32) NOT NULL DEFAULT 'Active',
        created_epoch BIGINT NOT NULL,
        resend_after_epoch BIGINT NOT NULL,
        expires_epoch BIGINT NOT NULL,
        verified_epoch BIGINT NULL,
        INDEX idx_admin_otp_admin_purpose (admin_id, purpose, status),
        CONSTRAINT fk_otp_admin FOREIGN KEY (admin_id) REFERENCES Admins(admin_id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS Admin_Sessions (
        session_id INT AUTO_INCREMENT PRIMARY KEY,
        jti VARCHAR(128) NOT NULL UNIQUE,
        admin_id INT NOT NULL,
        expires_epoch BIGINT NOT NULL,
        is_revoked TINYINT(1) NOT NULL DEFAULT 0,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        revoked_at DATETIME NULL,
        CONSTRAINT fk_sess_admin FOREIGN KEY (admin_id) REFERENCES Admins(admin_id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS Auth_Rate_Limits (
        rate_id INT AUTO_INCREMENT PRIMARY KEY,
        bucket_key VARCHAR(220) NOT NULL,
        created_epoch BIGINT NOT NULL,
        INDEX idx_rate_limit_bucket (bucket_key, created_epoch)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS Pharmacy_Owner (
        owner_profile_id INT AUTO_INCREMENT PRIMARY KEY,
        user_id INT NOT NULL UNIQUE,
        full_name VARCHAR(200) NOT NULL,
        mobile VARCHAR(20) NOT NULL,
        email VARCHAR(190) NOT NULL DEFAULT '',
        license_number VARCHAR(100) NOT NULL DEFAULT '',
        gstin VARCHAR(40) NOT NULL DEFAULT '',
        is_demo_data TINYINT(1) NOT NULL DEFAULT 0,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        CONSTRAINT fk_owner_user FOREIGN KEY (user_id) REFERENCES Users(user_id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS Pharmacies (
        pharmacy_id INT AUTO_INCREMENT PRIMARY KEY,
        owner_id INT NOT NULL,
        name VARCHAR(220) NOT NULL,
        address TEXT NOT NULL,
        city VARCHAR(100) NOT NULL DEFAULT 'Bengaluru',
        pincode VARCHAR(16) NOT NULL DEFAULT '',
        contact_number VARCHAR(30) NOT NULL,
        latitude DOUBLE NOT NULL,
        longitude DOUBLE NOT NULL,
        status VARCHAR(32) NOT NULL DEFAULT 'Pending',
        is_demo_data TINYINT(1) NOT NULL DEFAULT 0,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        INDEX idx_pharmacies_status (status),
        CONSTRAINT fk_ph_owner FOREIGN KEY (owner_id) REFERENCES Users(user_id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS Medicines (
        medicine_id INT AUTO_INCREMENT PRIMARY KEY,
        name VARCHAR(180) NOT NULL,
        kannada_name VARCHAR(255) NOT NULL DEFAULT '',
        aliases TEXT NOT NULL,
        strength VARCHAR(64) NOT NULL,
        dosage_form VARCHAR(64) NOT NULL,
        manufacturer VARCHAR(180) NOT NULL DEFAULT '',
        category VARCHAR(120) NOT NULL DEFAULT 'General',
        description TEXT NOT NULL,
        image_path VARCHAR(255) NOT NULL DEFAULT '',
        requires_prescription TINYINT(1) NOT NULL DEFAULT 0,
        is_demo_data TINYINT(1) NOT NULL DEFAULT 0,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE KEY uq_med_identity (name, strength, dosage_form)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS Suppliers (
        supplier_id INT AUTO_INCREMENT PRIMARY KEY,
        pharmacy_id INT NOT NULL,
        name VARCHAR(200) NOT NULL,
        contact_person VARCHAR(150) NOT NULL DEFAULT '',
        phone VARCHAR(30) NOT NULL DEFAULT '',
        email VARCHAR(190) NOT NULL DEFAULT '',
        address TEXT NOT NULL,
        is_demo_data TINYINT(1) NOT NULL DEFAULT 0,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        INDEX idx_suppliers_pharmacy (pharmacy_id),
        CONSTRAINT fk_sup_pharmacy FOREIGN KEY (pharmacy_id) REFERENCES Pharmacies(pharmacy_id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS Inventory (
        inventory_id INT AUTO_INCREMENT PRIMARY KEY,
        pharmacy_id INT NOT NULL,
        medicine_id INT NOT NULL,
        batch_number VARCHAR(80) NOT NULL DEFAULT '',
        expiry_date VARCHAR(20) NOT NULL,
        quantity INT NOT NULL CHECK (quantity >= 0),
        purchase_price DECIMAL(10, 2) NOT NULL DEFAULT 0.00,
        price DECIMAL(10, 2) NOT NULL DEFAULT 0.00,
        min_stock_level INT NOT NULL DEFAULT 10,
        is_demo_data TINYINT(1) NOT NULL DEFAULT 0,
        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        UNIQUE KEY uq_inv_batch (pharmacy_id, medicine_id, batch_number),
        INDEX idx_inventory_pharmacy (pharmacy_id),
        INDEX idx_inventory_medicine (medicine_id),
        CONSTRAINT fk_inv_pharmacy FOREIGN KEY (pharmacy_id) REFERENCES Pharmacies(pharmacy_id) ON DELETE CASCADE,
        CONSTRAINT fk_inv_medicine FOREIGN KEY (medicine_id) REFERENCES Medicines(medicine_id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS Sales (
        sale_id INT AUTO_INCREMENT PRIMARY KEY,
        invoice_number VARCHAR(64) NOT NULL DEFAULT '',
        pharmacy_id INT NOT NULL,
        inventory_id INT NOT NULL,
        medicine_id INT NOT NULL,
        quantity_sold INT NOT NULL CHECK (quantity_sold > 0),
        unit_price DECIMAL(10, 2) NOT NULL DEFAULT 0.00,
        discount_percent DECIMAL(5, 2) NOT NULL DEFAULT 0.00,
        discount_amount DECIMAL(10, 2) NOT NULL DEFAULT 0.00,
        net_amount DECIMAL(10, 2) NOT NULL DEFAULT 0.00,
        total_amount DECIMAL(10, 2) NOT NULL DEFAULT 0.00,
        customer_name VARCHAR(200) NOT NULL DEFAULT 'Walk-In Customer',
        authorized_by VARCHAR(180) NOT NULL DEFAULT '',
        sale_date VARCHAR(20) NOT NULL,
        recorded_by INT NULL,
        is_demo_data TINYINT(1) NOT NULL DEFAULT 0,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        INDEX idx_sales_pharmacy_date (pharmacy_id, sale_date),
        CONSTRAINT fk_sale_pharmacy FOREIGN KEY (pharmacy_id) REFERENCES Pharmacies(pharmacy_id) ON DELETE CASCADE,
        CONSTRAINT fk_sale_inventory FOREIGN KEY (inventory_id) REFERENCES Inventory(inventory_id) ON DELETE CASCADE,
        CONSTRAINT fk_sale_medicine FOREIGN KEY (medicine_id) REFERENCES Medicines(medicine_id) ON DELETE CASCADE,
        CONSTRAINT fk_sale_recorded_by FOREIGN KEY (recorded_by) REFERENCES Users(user_id) ON DELETE SET NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS Sales_Details (
        detail_id INT AUTO_INCREMENT PRIMARY KEY,
        sale_id INT NOT NULL,
        inventory_id INT NOT NULL,
        medicine_id INT NOT NULL,
        medicine_label VARCHAR(255) NOT NULL,
        batch_number VARCHAR(80) NOT NULL DEFAULT '',
        quantity INT NOT NULL CHECK (quantity > 0),
        unit_price DECIMAL(10, 2) NOT NULL DEFAULT 0.00,
        line_total DECIMAL(10, 2) NOT NULL DEFAULT 0.00,
        INDEX idx_sales_details_sale (sale_id),
        CONSTRAINT fk_sd_sale FOREIGN KEY (sale_id) REFERENCES Sales(sale_id) ON DELETE CASCADE,
        CONSTRAINT fk_sd_inventory FOREIGN KEY (inventory_id) REFERENCES Inventory(inventory_id) ON DELETE CASCADE,
        CONSTRAINT fk_sd_medicine FOREIGN KEY (medicine_id) REFERENCES Medicines(medicine_id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS Stock_History (
        history_id INT AUTO_INCREMENT PRIMARY KEY,
        pharmacy_id INT NOT NULL,
        inventory_id INT NULL,
        medicine_id INT NOT NULL,
        change_type VARCHAR(64) NOT NULL,
        quantity_change INT NOT NULL,
        quantity_before INT NOT NULL,
        quantity_after INT NOT NULL,
        reference_note VARCHAR(255) NOT NULL DEFAULT '',
        actor_id INT NULL,
        actor_name VARCHAR(180) NOT NULL DEFAULT 'System',
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        INDEX idx_stock_history_pharmacy (pharmacy_id, created_at),
        CONSTRAINT fk_sh_pharmacy FOREIGN KEY (pharmacy_id) REFERENCES Pharmacies(pharmacy_id) ON DELETE CASCADE,
        CONSTRAINT fk_sh_inventory FOREIGN KEY (inventory_id) REFERENCES Inventory(inventory_id) ON DELETE SET NULL,
        CONSTRAINT fk_sh_medicine FOREIGN KEY (medicine_id) REFERENCES Medicines(medicine_id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS Purchase_Orders (
        po_id INT AUTO_INCREMENT PRIMARY KEY,
        pharmacy_id INT NOT NULL,
        supplier_id INT NULL,
        inventory_id INT NULL,
        medicine_id INT NOT NULL,
        batch_number VARCHAR(80) NOT NULL DEFAULT '',
        expiry_date VARCHAR(20) NOT NULL,
        ordered_qty INT NOT NULL CHECK (ordered_qty > 0),
        unit_cost DECIMAL(10, 2) NOT NULL DEFAULT 0.00,
        total_cost DECIMAL(10, 2) NOT NULL DEFAULT 0.00,
        status VARCHAR(32) NOT NULL DEFAULT 'Received',
        notes TEXT NOT NULL,
        created_by INT NULL,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        received_at DATETIME NULL,
        INDEX idx_purchase_orders_pharmacy (pharmacy_id, created_at),
        CONSTRAINT fk_po_pharmacy FOREIGN KEY (pharmacy_id) REFERENCES Pharmacies(pharmacy_id) ON DELETE CASCADE,
        CONSTRAINT fk_po_supplier FOREIGN KEY (supplier_id) REFERENCES Suppliers(supplier_id) ON DELETE SET NULL,
        CONSTRAINT fk_po_inventory FOREIGN KEY (inventory_id) REFERENCES Inventory(inventory_id) ON DELETE SET NULL,
        CONSTRAINT fk_po_medicine FOREIGN KEY (medicine_id) REFERENCES Medicines(medicine_id) ON DELETE CASCADE,
        CONSTRAINT fk_po_creator FOREIGN KEY (created_by) REFERENCES Users(user_id) ON DELETE SET NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS Reservations (
        reservation_id INT AUTO_INCREMENT PRIMARY KEY,
        customer_id INT NOT NULL,
        pharmacy_id INT NOT NULL,
        status VARCHAR(32) NOT NULL DEFAULT 'Pending',
        prepayment_status VARCHAR(32) NOT NULL DEFAULT 'Unpaid',
        prepayment_ref VARCHAR(80) NOT NULL DEFAULT '',
        total_amount DECIMAL(10, 2) NOT NULL DEFAULT 0.00,
        deposit_paid DECIMAL(10, 2) NOT NULL DEFAULT 0.00,
        remaining_amount DECIMAL(10, 2) NOT NULL DEFAULT 0.00,
        pickup_time VARCHAR(40) NOT NULL DEFAULT '',
        owner_payment_number VARCHAR(32) NOT NULL DEFAULT '',
        forfeit_on_late TINYINT(1) NOT NULL DEFAULT 1,
        notes TEXT NOT NULL,
        is_demo_data TINYINT(1) NOT NULL DEFAULT 0,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        INDEX idx_reservations_customer (customer_id),
        INDEX idx_reservations_pharmacy (pharmacy_id),
        CONSTRAINT fk_res_customer FOREIGN KEY (customer_id) REFERENCES Users(user_id) ON DELETE CASCADE,
        CONSTRAINT fk_res_pharmacy FOREIGN KEY (pharmacy_id) REFERENCES Pharmacies(pharmacy_id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS Reservation_Items (
        item_id INT AUTO_INCREMENT PRIMARY KEY,
        reservation_id INT NOT NULL,
        inventory_id INT NOT NULL,
        medicine_id INT NOT NULL,
        quantity INT NOT NULL CHECK (quantity > 0),
        unit_price DECIMAL(10, 2) NOT NULL DEFAULT 0.00,
        CONSTRAINT fk_ri_reservation FOREIGN KEY (reservation_id) REFERENCES Reservations(reservation_id) ON DELETE CASCADE,
        CONSTRAINT fk_ri_inventory FOREIGN KEY (inventory_id) REFERENCES Inventory(inventory_id) ON DELETE CASCADE,
        CONSTRAINT fk_ri_medicine FOREIGN KEY (medicine_id) REFERENCES Medicines(medicine_id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS Activity_Logs (
        log_id INT AUTO_INCREMENT PRIMARY KEY,
        actor_id INT NULL,
        actor_role VARCHAR(32) NOT NULL,
        actor_name VARCHAR(200) NOT NULL,
        pharmacy_id INT NULL,
        activity_type VARCHAR(100) NOT NULL,
        description TEXT NOT NULL,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        INDEX idx_activity_created (created_at),
        CONSTRAINT fk_act_pharmacy FOREIGN KEY (pharmacy_id) REFERENCES Pharmacies(pharmacy_id) ON DELETE SET NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS Complaints (
        complaint_id INT AUTO_INCREMENT PRIMARY KEY,
        user_id INT NOT NULL,
        pharmacy_id INT NULL,
        subject VARCHAR(255) NOT NULL,
        description TEXT NOT NULL,
        status VARCHAR(32) NOT NULL DEFAULT 'Open',
        admin_notes TEXT NOT NULL,
        is_demo_data TINYINT(1) NOT NULL DEFAULT 0,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        CONSTRAINT fk_cmp_user FOREIGN KEY (user_id) REFERENCES Users(user_id) ON DELETE CASCADE,
        CONSTRAINT fk_cmp_pharmacy FOREIGN KEY (pharmacy_id) REFERENCES Pharmacies(pharmacy_id) ON DELETE SET NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS Medicine_Search_Logs (
        search_id INT AUTO_INCREMENT PRIMARY KEY,
        user_id INT NULL,
        query_text VARCHAR(255) NOT NULL,
        normalized_query VARCHAR(255) NOT NULL,
        matched_medicine_id INT NULL,
        search_language VARCHAR(16) NOT NULL DEFAULT 'en',
        result_count INT NOT NULL DEFAULT 0,
        is_demo_data TINYINT(1) NOT NULL DEFAULT 0,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        INDEX idx_search_logs_created (created_at),
        CONSTRAINT fk_msl_user FOREIGN KEY (user_id) REFERENCES Users(user_id) ON DELETE SET NULL,
        CONSTRAINT fk_msl_med FOREIGN KEY (matched_medicine_id) REFERENCES Medicines(medicine_id) ON DELETE SET NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS AI_Stock_Predictions (
        prediction_id INT AUTO_INCREMENT PRIMARY KEY,
        pharmacy_id INT NOT NULL,
        inventory_id INT NOT NULL UNIQUE,
        medicine_id INT NOT NULL,
        medicine_name VARCHAR(255) NOT NULL,
        category VARCHAR(120) NOT NULL DEFAULT 'General',
        current_stock INT NOT NULL DEFAULT 0,
        min_stock_level INT NOT NULL DEFAULT 10,
        avg_daily_sales DOUBLE NOT NULL DEFAULT 0,
        predicted_7d_demand DOUBLE NOT NULL DEFAULT 0,
        predicted_14d_demand DOUBLE NOT NULL DEFAULT 0,
        days_until_stockout DOUBLE NOT NULL DEFAULT 999,
        estimated_stockout_date VARCHAR(20) NOT NULL DEFAULT '',
        risk_level VARCHAR(32) NOT NULL DEFAULT 'Low',
        recommended_purchase_qty INT NOT NULL DEFAULT 0,
        seasonal_demand_tag VARCHAR(120) NOT NULL DEFAULT '',
        seasonal_insight TEXT NOT NULL,
        model_method VARCHAR(120) NOT NULL DEFAULT 'DEMO ESTIMATE',
        is_demo_estimate TINYINT(1) NOT NULL DEFAULT 1,
        explanation TEXT NOT NULL,
        generated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        INDEX idx_ai_pred_pharmacy (pharmacy_id, risk_level),
        CONSTRAINT fk_pred_pharmacy FOREIGN KEY (pharmacy_id) REFERENCES Pharmacies(pharmacy_id) ON DELETE CASCADE,
        CONSTRAINT fk_pred_inventory FOREIGN KEY (inventory_id) REFERENCES Inventory(inventory_id) ON DELETE CASCADE,
        CONSTRAINT fk_pred_medicine FOREIGN KEY (medicine_id) REFERENCES Medicines(medicine_id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS User_Location_Sessions (
        location_id INT AUTO_INCREMENT PRIMARY KEY,
        user_id INT NULL UNIQUE,
        permission_granted TINYINT(1) NOT NULL DEFAULT 0,
        latitude DOUBLE NOT NULL,
        longitude DOUBLE NOT NULL,
        accuracy_meters DOUBLE NOT NULL DEFAULT 0,
        source VARCHAR(32) NOT NULL DEFAULT 'gps',
        area_label VARCHAR(200) NOT NULL DEFAULT '',
        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        CONSTRAINT fk_uls_user FOREIGN KEY (user_id) REFERENCES Users(user_id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
]


def init_db(db_path: Optional[str | Path] = None) -> None:
    """Create all database tables and indexes on active MySQL or SQLite backend without dropping existing data."""
    backend = get_active_db_backend(db_path)
    if backend == "mysql":
        with transaction() as conn:
            for statement in MYSQL_SCHEMA_STATEMENTS:
                conn.execute(statement)
            try:
                conn.execute("ALTER TABLE Pharmacies ADD COLUMN pincode VARCHAR(16) NOT NULL DEFAULT ''")
            except Exception:
                pass
        return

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

        res_cols = {row["name"] for row in conn.execute("PRAGMA table_info(Reservations)").fetchall()}
        for col_name, sql in (
            ("deposit_paid", "ALTER TABLE Reservations ADD COLUMN deposit_paid REAL NOT NULL DEFAULT 0;"),
            ("remaining_amount", "ALTER TABLE Reservations ADD COLUMN remaining_amount REAL NOT NULL DEFAULT 0;"),
            ("pickup_time", "ALTER TABLE Reservations ADD COLUMN pickup_time TEXT NOT NULL DEFAULT '';"),
            ("owner_payment_number", "ALTER TABLE Reservations ADD COLUMN owner_payment_number TEXT NOT NULL DEFAULT '';"),
            ("forfeit_on_late", "ALTER TABLE Reservations ADD COLUMN forfeit_on_late INTEGER NOT NULL DEFAULT 1;"),
        ):
            if col_name not in res_cols:
                conn.execute(sql)

        ph_cols = {row["name"] for row in conn.execute("PRAGMA table_info(Pharmacies)").fetchall()}
        if "pincode" not in ph_cols:
            conn.execute("ALTER TABLE Pharmacies ADD COLUMN pincode TEXT NOT NULL DEFAULT '';")
