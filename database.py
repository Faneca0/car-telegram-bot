"""SQLite persistence for the Telegram vehicle bot (Python 3.10+).

Keeps the original public API and existing database tables. Record keys are
opaque: bot.py supplies user-scoped keys for guests. Access control belongs
at the bot boundary; never accept a record key directly from a user.
"""
from __future__ import annotations

import json
import math
import os
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from collections.abc import Mapping

DB_NAME = os.getenv("CAR_DB_PATH", "car_reports.db")
_TIMEOUT = 15
_SPEC_FIELDS = ("make", "model", "year", "engine", "country")
_ROW_FIELDS = {"vin", "raw_specs", "updated_at"}
_UNKNOWN = {"", "n/d", "n/a", "nd", "unknown", "desconhecido", "desconhecida", "none", "null", "-"}


def _now():
    return datetime.now(timezone.utc)


def _timestamp():
    return _now().isoformat(timespec="microseconds")


@contextmanager
def _connection(*, write=False):
    conn = sqlite3.connect(DB_NAME, timeout=_TIMEOUT, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(f"PRAGMA busy_timeout = {_TIMEOUT * 1000}")
        if write:
            conn.execute("BEGIN IMMEDIATE")
        else:
            conn.execute("BEGIN")
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    # WAL must be enabled outside a transaction. Existing data is not deleted.
    conn = sqlite3.connect(DB_NAME, timeout=_TIMEOUT, isolation_level=None)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
    finally:
        conn.close()
    with _connection(write=True) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS vehicles (
            vin TEXT PRIMARY KEY, make TEXT, model TEXT, year TEXT,
            engine TEXT, country TEXT, raw_specs TEXT, updated_at TEXT
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, vin TEXT NOT NULL,
            event_date TEXT, event_type TEXT NOT NULL, mileage INTEGER,
            source TEXT, reliability TEXT, details TEXT,
            FOREIGN KEY(vin) REFERENCES vehicles(vin)
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS allowed_users (
            user_id INTEGER PRIMARY KEY, label TEXT, added_at TEXT
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS query_cache (
            cache_key TEXT PRIMARY KEY, payload_json TEXT, created_at TEXT
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_events_vehicle_date ON events(vin, event_date, id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_cache_created ON query_cache(created_at)")


def _key(value, limit=512):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or '\x00' in value:
        raise ValueError("Chave inválida.")
    return value


def _user_id(value):
    if isinstance(value, bool) or not isinstance(value, int) or not 0 < value <= 2**63 - 1:
        raise ValueError("ID Telegram inválido.")
    return value


def is_user_allowed(user_id, owner_id):
    try:
        uid = _user_id(user_id)
    except ValueError:
        return False
    if isinstance(owner_id, int) and not isinstance(owner_id, bool) and uid == owner_id:
        return True
    with _connection() as conn:
        return conn.execute("SELECT 1 FROM allowed_users WHERE user_id=?", (uid,)).fetchone() is not None


def grant_access(user_id, label="Convidado"):
    uid = _user_id(user_id)
    with _connection(write=True) as conn:
        conn.execute("""INSERT INTO allowed_users(user_id,label,added_at) VALUES(?,?,?)
            ON CONFLICT(user_id) DO UPDATE SET label=excluded.label""",
            (uid, str(label or "Convidado")[:200], _timestamp()))


def revoke_access(user_id):
    """Revokes guest access; does not delete the guest's existing history."""
    with _connection(write=True) as conn:
        return conn.execute("DELETE FROM allowed_users WHERE user_id=?", (_user_id(user_id),)).rowcount > 0


def _encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _decode(value, default=None):
    try:
        return json.loads(value)
    except (ValueError, TypeError):
        return default


def _parse_timestamp(value):
    try:
        dt = datetime.fromisoformat(value)
        # The original code saved local, naive timestamps. Interpret them
        # in the host's local timezone, then normalize to UTC.
        return dt.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def get_cached_response(cache_key, max_age_hours=24):
    key = _key(cache_key, 1024)
    if isinstance(max_age_hours, bool) or not isinstance(max_age_hours, (int, float)) or not math.isfinite(max_age_hours) or not 0 <= max_age_hours <= 87600:
        raise ValueError("Validade da cache inválida.")
    with _connection() as conn:
        row = conn.execute("SELECT payload_json,created_at FROM query_cache WHERE cache_key=?", (key,)).fetchone()
    if row is None:
        return None
    created = _parse_timestamp(row["created_at"])
    if created is None or not timedelta(0) <= _now() - created <= timedelta(hours=max_age_hours):
        return None
    return _decode(row["payload_json"])


def set_cached_response(cache_key, payload):
    """For public connector results only, or explicitly user-scoped keys."""
    key = _key(cache_key, 1024)
    encoded = _encode(payload)
    with _connection(write=True) as conn:
        conn.execute("""INSERT INTO query_cache(cache_key,payload_json,created_at) VALUES(?,?,?)
            ON CONFLICT(cache_key) DO UPDATE SET payload_json=excluded.payload_json,
            created_at=excluded.created_at""", (key, encoded, _timestamp()))


def _known(value):
    return value is not None and (not isinstance(value, str) or value.strip().casefold() not in _UNKNOWN)


def _specs_from_row(row):
    if row is None:
        return {}
    raw = _decode(row["raw_specs"], {})
    result = {k: v for k, v in raw.items() if k not in _ROW_FIELDS} if isinstance(raw, dict) else {}
    for field in _SPEC_FIELDS:
        if _known(row[field]):
            result[field] = row[field]
    return result


def upsert_vehicle(vin, specs):
    key = _key(vin)
    if not isinstance(specs, Mapping):
        raise TypeError("As especificações devem ser um dicionário.")
    with _connection(write=True) as conn:
        old = conn.execute("SELECT * FROM vehicles WHERE vin=?", (key,)).fetchone()
        merged = _specs_from_row(old)
        # bot.py can pass a previously read DB row merged with connector data.
        # Never recursively serialize raw_specs, or mistake the scoped key for a VIN.
        for field, value in specs.items():
            if field in _ROW_FIELDS or not _known(value):
                continue
            if field in _SPEC_FIELDS:
                if isinstance(value, bool) or not isinstance(value, (str, int, float)):
                    continue
                value = str(value).strip()
            merged[field] = value
        encoded = _encode(merged)
        values = [str(merged.get(field, "N/D")) for field in _SPEC_FIELDS]
        conn.execute("""INSERT INTO vehicles(vin,make,model,year,engine,country,raw_specs,updated_at)
            VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(vin) DO UPDATE SET
            make=excluded.make,model=excluded.model,year=excluded.year,
            engine=excluded.engine,country=excluded.country,raw_specs=excluded.raw_specs,
            updated_at=excluded.updated_at""", (key, *values, encoded, _timestamp()))


def _event_day(value):
    if value is None or (isinstance(value, str) and value.strip().casefold() in _UNKNOWN | {"data n/d"}):
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        day = value
    elif isinstance(value, str):
        try:
            day = date.fromisoformat(value)
            if day.isoformat() != value:
                raise ValueError
        except ValueError:
            raise ValueError("Data do evento inválida; usa AAAA-MM-DD.") from None
    else:
        raise ValueError("Data do evento inválida.")
    if day > date.today():
        raise ValueError("Data de evento futura.")
    return day.isoformat()


def add_event(vin, event_date, event_type, mileage, source, details, reliability="media"):
    key = _key(vin)
    day = _event_day(event_date)
    if mileage is not None and (isinstance(mileage, bool) or not isinstance(mileage, int) or not 0 <= mileage <= 5_000_000):
        raise ValueError("Quilometragem inválida; deve ser um inteiro em km.")
    if not isinstance(event_type, str) or not event_type.strip():
        raise ValueError("Tipo de evento inválido.")
    event_type = event_type.strip()
    source = str(source or "Fonte desconhecida")
    details = str(details or "")
    reliability = str(reliability or "baixa").strip().casefold()
    reliability = {"média": "media"}.get(reliability, reliability)
    if reliability not in {"alta", "media", "baixa"}:
        reliability = "baixa"
    # BEGIN IMMEDIATE makes the deduplication and insertion atomic, including
    # across processes. IS compares NULL correctly. Different mileage values
    # must be preserved as potentially conflicting evidence.
    with _connection(write=True) as conn:
        if conn.execute("SELECT 1 FROM vehicles WHERE vin=?", (key,)).fetchone() is None:
            raise ValueError("Veículo inexistente; regista-o antes de adicionar eventos.")
        duplicate = conn.execute("""SELECT id FROM events WHERE vin=? AND event_date IS ?
            AND event_type=? AND mileage IS ? AND source IS ? AND details IS ? LIMIT 1""",
            (key, day, event_type, mileage, source, details)).fetchone()
        if duplicate:
            return False
        conn.execute("""INSERT INTO events(vin,event_date,event_type,mileage,source,reliability,details)
            VALUES(?,?,?,?,?,?,?)""", (key, day, event_type, mileage, source, reliability, details))
        return True


def get_vehicle_data(vin):
    key = _key(vin)
    with _connection() as conn:
        vehicle = conn.execute("SELECT * FROM vehicles WHERE vin=?", (key,)).fetchone()
        rows = conn.execute("""SELECT * FROM events WHERE vin=?
            ORDER BY event_date IS NULL, event_date ASC,id ASC""", (key,)).fetchall()
    if vehicle is None:
        return None, []
    result = dict(vehicle)
    # Preserve old vehicle columns and extra connector fields, but do not
    # expose the Telegram user ID in the vehicle identifier returned to the bot.
    result = {**_specs_from_row(vehicle), **result}
    if key.startswith("USER_") and ":" in key:
        result["vin"] = key.split(":", 1)[1]
    events = []
    for row in rows:
        event = dict(row)
        # The DB column vin is an opaque record key, NOT document evidence of VIN.
        # Do not pass that key (or a guest Telegram ID) into reports or AI prompts.
        event.pop("vin", None)
        event["date"] = event["event_date"]
        event["type"] = event["event_type"]
        events.append(event)
    return result, events