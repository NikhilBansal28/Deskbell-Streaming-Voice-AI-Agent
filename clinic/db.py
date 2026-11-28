"""SQLite storage for the demo clinic: doctors, appointments and call logs."""

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta
from pathlib import Path

from dotenv import load_dotenv

DB_PATH = Path(__file__).resolve().parent.parent / "clinic.db"

load_dotenv()  # so CLINIC_FILE can be set in .env

# Everything specific to one clinic lives in clinic.json: its name, doctors, hours and
# the receptionist's name. A different clinic is a different file, not a code change.
SETTINGS_PATH = Path(os.getenv("CLINIC_FILE", Path(__file__).resolve().parent.parent / "clinic.json"))
SETTINGS = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))

PRODUCT = SETTINGS["product"]
ASSISTANT = SETTINGS["assistant"]["name"]
CLINIC = SETTINGS["clinic"]
DOCTORS = [(d["id"], d["name"], d["specialty"], d["fee"]) for d in SETTINGS["doctors"]]

# Sessions a day, as (start, end) times. The clinic is closed on Sundays.
SESSIONS = [(time.fromisoformat(start), time.fromisoformat(end)) for start, end in SETTINGS["sessions"]]
SLOT_MINUTES = SETTINGS["slot_minutes"]
BOOKING_WINDOW_DAYS = SETTINGS["booking_window_days"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS doctors (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    specialty TEXT NOT NULL,
    fee INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS appointments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doctor_id INTEGER NOT NULL REFERENCES doctors(id),
    day TEXT NOT NULL,
    slot TEXT NOT NULL,
    patient_name TEXT NOT NULL,
    phone TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'booked',
    created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_booking_per_slot
    ON appointments(doctor_id, day, slot) WHERE status = 'booked';
CREATE TABLE IF NOT EXISTS calls (
    id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    ended_at TEXT
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    call_id TEXT NOT NULL REFERENCES calls(id),
    at TEXT NOT NULL,
    kind TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS handled (
    key TEXT PRIMARY KEY,
    at TEXT NOT NULL
);
"""


@contextmanager
def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        conn.executemany(
            "INSERT OR IGNORE INTO doctors (id, name, specialty, fee) VALUES (?, ?, ?, ?)",
            DOCTORS,
        )


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def all_slots() -> list[str]:
    slots = []
    for start, end in SESSIONS:
        cursor = datetime.combine(date.today(), start)
        stop = datetime.combine(date.today(), end)
        while cursor < stop:
            slots.append(cursor.strftime("%H:%M"))
            cursor += timedelta(minutes=SLOT_MINUTES)
    return slots


def list_doctors() -> list[dict]:
    with connect() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM doctors ORDER BY id")]


def get_doctor(doctor_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM doctors WHERE id = ?", (doctor_id,)).fetchone()
        return dict(row) if row else None


def check_day(day: str) -> tuple[date | None, str | None]:
    """Parse a YYYY-MM-DD day and check the clinic takes bookings on it."""
    try:
        parsed = date.fromisoformat(day)
    except ValueError:
        return None, "The date must be in YYYY-MM-DD format."
    today = date.today()
    if parsed < today:
        return None, "That date is in the past."
    if parsed > today + timedelta(days=BOOKING_WINDOW_DAYS):
        return None, f"Bookings are only open for the next {BOOKING_WINDOW_DAYS} days."
    if parsed.weekday() == 6:
        return None, "The clinic is closed on Sundays."
    return parsed, None


def free_slots(doctor_id: int, day: str) -> list[str]:
    with connect() as conn:
        taken = {
            r["slot"]
            for r in conn.execute(
                "SELECT slot FROM appointments WHERE doctor_id = ? AND day = ? AND status = 'booked'",
                (doctor_id, day),
            )
        }
    slots = [s for s in all_slots() if s not in taken]
    if day == date.today().isoformat():
        current = datetime.now().strftime("%H:%M")
        slots = [s for s in slots if s > current]
    return slots


def book(doctor_id: int, day: str, slot: str, patient_name: str, phone: str) -> int | None:
    """Book a slot. Returns the appointment id, or None if the slot was just taken."""
    try:
        with connect() as conn:
            cur = conn.execute(
                "INSERT INTO appointments (doctor_id, day, slot, patient_name, phone, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (doctor_id, day, slot, patient_name, phone, now_iso()),
            )
            return cur.lastrowid
    except sqlite3.IntegrityError:
        return None


def appointments_for_phone(phone: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT a.id, a.day, a.slot, a.patient_name, d.name AS doctor, d.id AS doctor_id"
            " FROM appointments a JOIN doctors d ON d.id = a.doctor_id"
            " WHERE a.phone = ? AND a.status = 'booked' AND a.day >= ?"
            " ORDER BY a.day, a.slot",
            (phone, date.today().isoformat()),
        )
        return [dict(r) for r in rows]


def get_appointment(appointment_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM appointments WHERE id = ? AND status = 'booked'", (appointment_id,)
        ).fetchone()
        return dict(row) if row else None


def cancel(appointment_id: int) -> bool:
    with connect() as conn:
        cur = conn.execute(
            "UPDATE appointments SET status = 'cancelled' WHERE id = ? AND status = 'booked'",
            (appointment_id,),
        )
        return cur.rowcount == 1


def reschedule(appointment_id: int, day: str, slot: str) -> bool:
    """Move a booking. Returns False if the new slot was just taken."""
    try:
        with connect() as conn:
            cur = conn.execute(
                "UPDATE appointments SET day = ?, slot = ? WHERE id = ? AND status = 'booked'",
                (day, slot, appointment_id),
            )
            return cur.rowcount == 1
    except sqlite3.IntegrityError:
        return False


def start_call(call_id: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO calls (id, started_at) VALUES (?, ?)", (call_id, now_iso())
        )


def end_call(call_id: str) -> None:
    with connect() as conn:
        conn.execute("UPDATE calls SET ended_at = ? WHERE id = ?", (now_iso(), call_id))


def log_event(call_id: str, kind: str, data: dict) -> None:
    """Record one thing that happened on a call: a spoken turn, a tool call or a handoff."""
    with connect() as conn:
        conn.execute(
            "INSERT INTO events (call_id, at, kind, data) VALUES (?, ?, ?, ?)",
            (call_id, now_iso(), kind, json.dumps(data, ensure_ascii=False)),
        )
