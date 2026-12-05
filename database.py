"""SQLite storage for the local Erasr client demonstration."""
from contextlib import contextmanager
from pathlib import Path
import os
import sqlite3

DEFAULT_PATH = Path(__file__).with_name("erasr_demo.sqlite3")

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS customers (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, account TEXT NOT NULL, location TEXT NOT NULL,
  pricing_category TEXT NOT NULL, markup REAL NOT NULL, discount REAL NOT NULL DEFAULT 0,
  minimum_margin REAL NOT NULL DEFAULT 15, delivery_fee REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS source_requests (
  id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, external_id TEXT NOT NULL,
  customer_id TEXT NOT NULL REFERENCES customers(id), repairer TEXT NOT NULL,
  vehicle_make TEXT, vehicle_model TEXT, vehicle_year INTEGER, vin TEXT, registration TEXT, registration_state TEXT,
  engine TEXT, transmission TEXT, received_at TEXT NOT NULL, required_by TEXT NOT NULL,
  request_text TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'NEW', response_json TEXT,
  UNIQUE(source, external_id)
);
CREATE TABLE IF NOT EXISTS source_lines (
  id INTEGER PRIMARY KEY AUTOINCREMENT, source_request_id INTEGER NOT NULL REFERENCES source_requests(id) ON DELETE CASCADE,
  description TEXT NOT NULL, quantity INTEGER NOT NULL, position TEXT, requested_ref TEXT
);
CREATE TABLE IF NOT EXISTS catalogue_parts (
  part_number TEXT PRIMARY KEY, description TEXT NOT NULL, category TEXT NOT NULL,
  make TEXT NOT NULL, model TEXT NOT NULL, year_from INTEGER NOT NULL, year_to INTEGER NOT NULL,
  transmission TEXT, position TEXT, restriction_note TEXT NOT NULL, evidence_source TEXT NOT NULL,
  part_type TEXT NOT NULL DEFAULT 'Aftermarket'
);
CREATE TABLE IF NOT EXISTS inventory (
  id INTEGER PRIMARY KEY AUTOINCREMENT, part_number TEXT NOT NULL REFERENCES catalogue_parts(part_number),
  sku TEXT, stock INTEGER NOT NULL, cost REAL NOT NULL, base_price REAL NOT NULL, eta TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS warehouse_stock (
  id INTEGER PRIMARY KEY AUTOINCREMENT, part_number TEXT NOT NULL REFERENCES catalogue_parts(part_number) ON DELETE CASCADE,
  city TEXT NOT NULL, state TEXT NOT NULL, stock INTEGER NOT NULL DEFAULT 0,
  inbound_quantity INTEGER NOT NULL DEFAULT 0, eta TEXT NOT NULL DEFAULT 'No inbound order',
  transfer_eta TEXT NOT NULL, UNIQUE(part_number, city)
);
CREATE TABLE IF NOT EXISTS contract_prices (
  customer_id TEXT NOT NULL REFERENCES customers(id), sku TEXT NOT NULL, price_ex_gst REAL NOT NULL,
  PRIMARY KEY(customer_id, sku)
);
CREATE TABLE IF NOT EXISTS company_settings (
  id INTEGER PRIMARY KEY CHECK(id=1), company_name TEXT NOT NULL, default_markup REAL NOT NULL,
  minimum_margin REAL NOT NULL, gst_rate REAL NOT NULL, delivery_fee REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS quotes (
  id INTEGER PRIMARY KEY AUTOINCREMENT, quote_number TEXT UNIQUE,
  source_request_id INTEGER UNIQUE NOT NULL REFERENCES source_requests(id), stage TEXT NOT NULL DEFAULT 'QUOTES',
  processing_status TEXT NOT NULL DEFAULT 'PENDING', imported_at TEXT NOT NULL, processed_at TEXT,
  finalised_at TEXT, approved_at TEXT, owner_status TEXT NOT NULL DEFAULT 'NOT_READY',
  employee_note TEXT NOT NULL DEFAULT '', allow_partial INTEGER NOT NULL DEFAULT 0,
  subtotal REAL NOT NULL DEFAULT 0, gst REAL NOT NULL DEFAULT 0, delivery_fee REAL NOT NULL DEFAULT 0,
  total REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS quote_lines (
  id INTEGER PRIMARY KEY AUTOINCREMENT, quote_id INTEGER NOT NULL REFERENCES quotes(id) ON DELETE CASCADE,
  source_line_id INTEGER NOT NULL REFERENCES source_lines(id), candidate_part_number TEXT,
  sku TEXT, fitment_status TEXT NOT NULL DEFAULT 'PENDING', evidence TEXT NOT NULL DEFAULT '',
  stock INTEGER, eta TEXT, cost REAL, original_price REAL, adjusted_price REAL,
  override_reason TEXT NOT NULL DEFAULT '', included INTEGER NOT NULL DEFAULT 1,
  line_status TEXT NOT NULL DEFAULT 'PENDING', resolution_note TEXT NOT NULL DEFAULT '',
  resolved_at TEXT, verification_status TEXT NOT NULL DEFAULT 'PENDING',
  verification_note TEXT NOT NULL DEFAULT '', verified_at TEXT,
  UNIQUE(quote_id, source_line_id)
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, quote_id INTEGER, event_type TEXT NOT NULL,
  message TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS email_messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT, gmail_uid TEXT UNIQUE, message_id TEXT UNIQUE,
  sender_name TEXT, sender_email TEXT NOT NULL, subject TEXT NOT NULL, received_at TEXT NOT NULL,
  body TEXT NOT NULL, ai_provider TEXT NOT NULL, extraction_json TEXT NOT NULL,
  status TEXT NOT NULL, missing_fields TEXT NOT NULL DEFAULT '',
  clarification_subject TEXT, clarification_body TEXT, gmail_action TEXT,
  source_request_id INTEGER REFERENCES source_requests(id), last_error TEXT,
  classification TEXT NOT NULL DEFAULT 'QUOTE_REQUEST', parent_message_id INTEGER,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS voice_calls (
  id INTEGER PRIMARY KEY AUTOINCREMENT, call_id TEXT UNIQUE NOT NULL, caller_name TEXT,
  caller_phone TEXT, status TEXT NOT NULL, extraction_json TEXT NOT NULL,
  missing_fields TEXT NOT NULL DEFAULT '', source_request_id INTEGER REFERENCES source_requests(id),
  received_at TEXT NOT NULL, transcript TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS restock_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, part_number TEXT NOT NULL REFERENCES catalogue_parts(part_number),
  quantity INTEGER NOT NULL, previous_stock INTEGER NOT NULL, new_stock INTEGER NOT NULL,
  note TEXT NOT NULL, created_at TEXT NOT NULL
);
"""

def db_path():
    return Path(os.environ.get("ERASR_FLASK_DB", DEFAULT_PATH))

@contextmanager
def connection():
    conn = sqlite3.connect(db_path(), timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def initialise():
    db_path().parent.mkdir(parents=True, exist_ok=True)
    with connection() as conn:
        conn.executescript(SCHEMA)
        columns = {item["name"] for item in conn.execute("PRAGMA table_info(quote_lines)").fetchall()}
        if "resolution_note" not in columns:
            conn.execute("ALTER TABLE quote_lines ADD COLUMN resolution_note TEXT NOT NULL DEFAULT ''")
        if "resolved_at" not in columns:
            conn.execute("ALTER TABLE quote_lines ADD COLUMN resolved_at TEXT")
        if "verification_status" not in columns:
            conn.execute("ALTER TABLE quote_lines ADD COLUMN verification_status TEXT NOT NULL DEFAULT 'PENDING'")
        if "verification_note" not in columns:
            conn.execute("ALTER TABLE quote_lines ADD COLUMN verification_note TEXT NOT NULL DEFAULT ''")
        if "verified_at" not in columns:
            conn.execute("ALTER TABLE quote_lines ADD COLUMN verified_at TEXT")
        catalogue_columns = {item["name"] for item in conn.execute("PRAGMA table_info(catalogue_parts)").fetchall()}
        if "part_type" not in catalogue_columns:
            conn.execute("ALTER TABLE catalogue_parts ADD COLUMN part_type TEXT NOT NULL DEFAULT 'Aftermarket'")
        source_columns = {item["name"] for item in conn.execute("PRAGMA table_info(source_requests)").fetchall()}
        if "registration_state" not in source_columns:
            conn.execute("ALTER TABLE source_requests ADD COLUMN registration_state TEXT")
        email_columns = {item["name"] for item in conn.execute("PRAGMA table_info(email_messages)").fetchall()}
        if "classification" not in email_columns:
            conn.execute("ALTER TABLE email_messages ADD COLUMN classification TEXT NOT NULL DEFAULT 'QUOTE_REQUEST'")
        if "parent_message_id" not in email_columns:
            conn.execute("ALTER TABLE email_messages ADD COLUMN parent_message_id INTEGER")

def rows(sql, params=()):
    with connection() as conn:
        return [dict(row) for row in conn.execute(sql, params).fetchall()]

def row(sql, params=()):
    with connection() as conn:
        found = conn.execute(sql, params).fetchone()
        return dict(found) if found else None
