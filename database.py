import json
import sqlite3
from datetime import datetime, timedelta

DB_NAME = "car_reports.db"


def init_db():
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS vehicles (
            vin TEXT PRIMARY KEY,
            make TEXT,
            model TEXT,
            year TEXT,
            engine TEXT,
            country TEXT,
            raw_specs TEXT,
            updated_at TEXT
        )
    """
    )
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            vin TEXT,
            event_date TEXT,
            event_type TEXT,
            mileage INTEGER,
            source TEXT,
            reliability TEXT,
            details TEXT,
            FOREIGN KEY(vin) REFERENCES vehicles(vin)
        )
    """
    )
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS allowed_users (
            user_id INTEGER PRIMARY KEY,
            label TEXT,
            added_at TEXT
        )
    """
    )
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS query_cache (
            cache_key TEXT PRIMARY KEY,
            payload_json TEXT,
            created_at TEXT
        )
    """
    )
    conn.commit()
    conn.close()


def is_user_allowed(user_id, owner_id):
    if user_id == owner_id:
        return True
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("SELECT 1 FROM allowed_users WHERE user_id=?", (user_id,))
    row = c.fetchone()
    conn.close()
    return row is not None


def grant_access(user_id, label="Convidado"):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute(
        """
        INSERT OR IGNORE INTO allowed_users (user_id, label, added_at)
        VALUES (?, ?, ?)
    """,
        (user_id, label, datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
    )
    conn.commit()
    conn.close()


def get_cached_response(cache_key, max_age_hours=24):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("SELECT payload_json, created_at FROM query_cache WHERE cache_key=?", (cache_key,))
    row = c.fetchone()
    conn.close()
    if not row:
        return None
    try:
        created = datetime.fromisoformat(row[1])
        if datetime.now() - created <= timedelta(hours=max_age_hours):
            return json.loads(row[0])
    except Exception:
        pass
    return None


def set_cached_response(cache_key, payload):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute(
        """
        INSERT INTO query_cache (cache_key, payload_json, created_at)
        VALUES (?, ?, ?)
        ON CONFLICT(cache_key) DO UPDATE SET
            payload_json=excluded.payload_json,
            created_at=excluded.created_at
    """,
        (cache_key, json.dumps(payload), datetime.now().isoformat()),
    )
    conn.commit()
    conn.close()


def upsert_vehicle(vin, specs):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute(
        """
        INSERT INTO vehicles (vin, make, model, year, engine, country, raw_specs, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(vin) DO UPDATE SET
            make=excluded.make,
            model=excluded.model,
            year=excluded.year,
            engine=excluded.engine,
            country=excluded.country,
            raw_specs=excluded.raw_specs,
            updated_at=excluded.updated_at
    """,
        (
            vin,
            specs.get("make", "N/D"),
            specs.get("model", "N/D"),
            specs.get("year", "N/D"),
            specs.get("engine", "N/D"),
            specs.get("country", "N/D"),
            json.dumps(specs),
            datetime.now().isoformat(),
        ),
    )
    conn.commit()
    conn.close()


def add_event(vin, event_date, event_type, mileage, source, details, reliability="media"):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute(
        """
        SELECT id FROM events
        WHERE vin=? AND event_date=? AND event_type=? AND source=? AND details=?
    """,
        (vin, event_date, event_type, source, details),
    )
    if not c.fetchone():
        c.execute(
            """
            INSERT INTO events (vin, event_date, event_type, mileage, source, reliability, details)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
            (vin, event_date, event_type, mileage, source, reliability, details),
        )
    conn.commit()
    conn.close()


def get_vehicle_data(vin):
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute("SELECT * FROM vehicles WHERE vin=?", (vin,))
    vehicle = c.fetchone()
    c.execute("SELECT * FROM events WHERE vin=? ORDER BY event_date ASC, id ASC", (vin,))
    events = [dict(row) for row in c.fetchall()]
    conn.close()
    return dict(vehicle) if vehicle else None, events
