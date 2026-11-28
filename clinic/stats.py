"""Turn the call log and the appointment book into what the dashboard shows."""

import json
import re
from datetime import date, datetime, time, timedelta
from statistics import median

from clinic import db

# Outcome of a call, decided by which actions succeeded. First match wins.
OUTCOMES = [
    ("book_appointment", "Booked"),
    ("reschedule_appointment", "Rescheduled"),
    ("cancel_appointment", "Cancelled"),
    ("transfer_to_human", "Handed to staff"),
]
BOOKING_TOOLS = {"find_slots", "book_appointment"}
CHANGE_TOOLS = {"find_appointments", "reschedule_appointment", "cancel_appointment"}
INFO_TOOLS = {"get_clinic_info", "list_doctors"}
DIARY_DAYS = 6


def mask_phone(phone: str | None) -> str | None:
    """Show only the last four digits. The dashboard is public in the demo."""
    digits = "".join(ch for ch in str(phone or "") if ch.isdigit())
    return "•••• " + digits[-4:] if len(digits) >= 4 else None


def short_name(name: str | None) -> str | None:
    """First name and last initial, for the same reason."""
    parts = str(name or "").split()
    if not parts:
        return None
    return parts[0] if len(parts) == 1 else f"{parts[0]} {parts[-1][0]}."


def spoken_day(day: str) -> str:
    """'2026-12-01' as 'Tue 1 Dec'. Anything unparseable is returned as it came."""
    try:
        parsed = date.fromisoformat(day)
    except ValueError:
        return day
    return f"{parsed:%a} {parsed.day} {parsed:%b}"


def desk_is_open(moment: datetime) -> bool:
    if moment.weekday() == 6:
        return False
    return any(start <= moment.time() < end for start, end in db.SESSIONS)


def _hour(moment: time) -> str:
    return moment.strftime("%I:%M %p").lstrip("0").replace(":00", "")


def desk_status(now: datetime | None = None) -> dict:
    """Whether staff are at the desk, and when that next changes."""
    now = now or datetime.now()
    if desk_is_open(now):
        closes = next(end for start, end in db.SESSIONS if start <= now.time() < end)
        return {"open": True, "label": f"Desk staffed until {_hour(closes)}"}
    for offset in range(8):
        day = now.date() + timedelta(days=offset)
        if day.weekday() == 6:
            continue
        for start, _ in db.SESSIONS:
            if datetime.combine(day, start) > now:
                when = "at" if offset == 0 else "tomorrow at" if offset == 1 else f"{day:%A} at"
                return {"open": False, "label": f"Desk closed, opens {when} {_hour(start)}"}
    return {"open": False, "label": "Desk closed"}


def period_start(days: int | None) -> str | None:
    """ISO timestamp for the start of a period ending today, or None for all time."""
    if not days:
        return None
    first_day = date.today() - timedelta(days=days - 1)
    return datetime.combine(first_day, time.min).isoformat(timespec="seconds")


def load_calls(since: str | None = None) -> list[dict]:
    """Every call that has at least one logged event, newest first."""
    with db.connect() as conn:
        calls = {
            r["id"]: {**dict(r), "events": []}
            for r in conn.execute("SELECT id, started_at, ended_at FROM calls")
            if since is None or r["started_at"] >= since
        }
        for r in conn.execute("SELECT call_id, at, kind, data FROM events ORDER BY id"):
            if r["call_id"] in calls:
                calls[r["call_id"]]["events"].append(
                    {"at": r["at"], "kind": r["kind"], **json.loads(r["data"])}
                )
    return sorted(
        (c for c in calls.values() if c["events"]),
        key=lambda c: c["started_at"],
        reverse=True,
    )


def _tools(call: dict) -> list[dict]:
    return [e for e in call["events"] if e["kind"] == "tool"]


def _succeeded(call: dict, tool: str) -> bool:
    return any(e["name"] == tool and e["result"].get("ok") for e in _tools(call))


def _caller_details(call: dict) -> tuple[str | None, str | None]:
    """The patient's name and phone number, if the call got as far as giving them."""
    name = phone = None
    for event in _tools(call):
        arguments = event.get("arguments") or {}
        name = arguments.get("patient_name") or name
        phone = arguments.get("phone") or phone
        for found in (event["result"].get("appointments") or [])[:1]:
            name = name or found.get("patient_name")
    return name, phone


def summarise_call(call: dict) -> dict:
    events = call["events"]
    tools = [e["name"] for e in _tools(call)]
    delays = [e["total_secs"] for e in events if e["kind"] == "latency"]
    # A call cut off by a server restart has no end time; fall back to its last event.
    ended_at = call["ended_at"] or events[-1]["at"]
    started = datetime.fromisoformat(call["started_at"])
    duration = (datetime.fromisoformat(ended_at) - started).total_seconds()
    outcome = next((label for tool, label in OUTCOMES if _succeeded(call, tool)), "Enquiry only")
    name, phone = _caller_details(call)
    return {
        "id": call["id"],
        "started_at": call["started_at"],
        "duration_secs": duration,
        "caller_turns": sum(e["kind"] == "caller" for e in events),
        "tool_calls": len(tools),
        "outcome": outcome,
        # Moving a booking also checks free times, so it doesn't count as wanting a new one.
        "wanted_booking": _succeeded(call, "book_appointment")
        or (bool(BOOKING_TOOLS & set(tools)) and not _succeeded(call, "reschedule_appointment")),
        "booked": _succeeded(call, "book_appointment"),
        "handed_off": _succeeded(call, "transfer_to_human"),
        "after_hours": not desk_is_open(started),
        "patient": short_name(name),
        "phone": mask_phone(phone),
        "median_delay_secs": round(median(delays), 2) if delays else None,
    }


def delay_parts(calls: list[dict]) -> list[dict]:
    """Median seconds each step adds to a reply, largest first."""
    by_key: dict[str, dict] = {}
    for call in calls:
        for event in call["events"]:
            if event["kind"] != "latency":
                continue
            # A step can appear more than once in a turn; add them up per turn.
            per_turn: dict[str, float] = {}
            for part in event["parts"]:
                per_turn[part["key"]] = per_turn.get(part["key"], 0) + part["secs"]
                by_key.setdefault(part["key"], {"label": part["label"], "values": []})
            for key, secs in per_turn.items():
                by_key[key]["values"].append(secs)
    parts = [
        {
            "key": key,
            "label": info["label"],
            "median_secs": round(median(info["values"]), 3),
            "turns": len(info["values"]),
        }
        for key, info in by_key.items()
    ]
    return sorted(parts, key=lambda p: p["median_secs"], reverse=True)


def reasons_for_calling(calls: list[dict]) -> list[dict]:
    """What callers wanted. A call can count under more than one reason."""
    counts = {
        "Book an appointment": 0,
        "Change or cancel a booking": 0,
        "Ask about the clinic": 0,
        "Speak to a person": 0,
        "Something else": 0,
    }
    for call in calls:
        used = {e["name"] for e in _tools(call)}
        matched = False
        if used & BOOKING_TOOLS:
            counts["Book an appointment"] += 1
            matched = True
        if used & CHANGE_TOOLS:
            counts["Change or cancel a booking"] += 1
            matched = True
        if "transfer_to_human" in used:
            counts["Speak to a person"] += 1
            matched = True
        if not matched and used & INFO_TOOLS:
            counts["Ask about the clinic"] += 1
            matched = True
        if not matched:
            counts["Something else"] += 1
    rows = [{"label": label, "calls": n} for label, n in counts.items() if n]
    return sorted(rows, key=lambda r: r["calls"], reverse=True)


def calls_by_hour(calls: list[dict]) -> list[dict]:
    """Calls per hour of the day, with whether the desk is normally staffed that hour."""
    counts = [0] * 24
    for call in calls:
        counts[datetime.fromisoformat(call["started_at"]).hour] += 1
    return [
        {
            "hour": hour,
            "calls": counts[hour],
            "desk_open": any(start.hour <= hour < end.hour for start, end in db.SESSIONS),
        }
        for hour in range(24)
    ]


def tool_use(calls: list[dict]) -> list[dict]:
    """How often each action ran and how often it was refused."""
    by_name: dict[str, dict] = {}
    for call in calls:
        for event in _tools(call):
            row = by_name.setdefault(event["name"], {"name": event["name"], "uses": 0, "refused": 0})
            row["uses"] += 1
            row["refused"] += not event["result"].get("ok")
    return sorted(by_name.values(), key=lambda r: r["uses"], reverse=True)


def follow_ups(calls: list[dict]) -> list[dict]:
    """Callers the front desk should ring back, newest first."""
    with db.connect() as conn:
        handled = {r["key"] for r in conn.execute("SELECT key FROM handled")}
    items = []
    for call in calls:
        summary = summarise_call(call)
        base = {
            "call_id": call["id"],
            "at": call["started_at"],
            "patient": summary["patient"],
            "phone": summary["phone"],
        }
        handoffs = [e for e in _tools(call) if e["name"] == "transfer_to_human"]
        if handoffs:
            key = f"handoff:{call['id']}"
            reason = (handoffs[-1].get("arguments") or {}).get("reason") or "No reason recorded."
            items.append(
                {**base, "key": key, "kind": "Asked for a person", "note": reason, "handled": key in handled}
            )
        elif summary["wanted_booking"] and not summary["booked"]:
            key = f"unbooked:{call['id']}"
            looked = [e for e in _tools(call) if e["name"] == "find_slots"]
            note = "Asked about appointments but didn't book."
            if looked:
                arguments = looked[-1].get("arguments") or {}
                doctor = db.get_doctor(int(arguments.get("doctor_id") or 0))
                if doctor and arguments.get("date"):
                    note = f"Looked at {doctor['name']} on {spoken_day(arguments['date'])} but didn't book."
            items.append(
                {**base, "key": key, "kind": "Left without booking", "note": note, "handled": key in handled}
            )
    return items


def set_handled(key: str, handled: bool) -> None:
    with db.connect() as conn:
        if handled:
            conn.execute(
                "INSERT OR IGNORE INTO handled (key, at) VALUES (?, ?)", (key, db.now_iso())
            )
        else:
            conn.execute("DELETE FROM handled WHERE key = ?", (key,))


def bookings_made(since: str | None) -> dict:
    """Appointments created in the period that are still booked, per doctor, with their fees."""
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT d.name, d.specialty, d.fee, COUNT(a.id) AS booked FROM doctors d"
            " LEFT JOIN appointments a ON a.doctor_id = d.id AND a.status = 'booked'"
            " AND (? IS NULL OR a.created_at >= ?)"
            " GROUP BY d.id ORDER BY booked DESC, d.id",
            (since, since),
        ).fetchall()
        cancelled = conn.execute(
            "SELECT COUNT(*) FROM appointments WHERE status = 'cancelled'"
            " AND (? IS NULL OR created_at >= ?)",
            (since, since),
        ).fetchone()[0]
    return {
        "by_doctor": [
            {
                "doctor": r["name"],
                "specialty": r["specialty"],
                "booked": r["booked"],
                "fees": r["booked"] * r["fee"],
            }
            for r in rows
        ],
        "appointments": sum(r["booked"] for r in rows),
        "fees": sum(r["booked"] * r["fee"] for r in rows),
        "cancelled": cancelled,
    }


def overview(days: int | None = None) -> dict:
    since = period_start(days)
    calls = load_calls(since)
    rows = [summarise_call(c) for c in calls]
    delays = [e["total_secs"] for c in calls for e in c["events"] if e["kind"] == "latency"]
    wanted = [r for r in rows if r["wanted_booking"]]
    alone = [r for r in rows if not r["handed_off"]]
    return {
        "days": days,
        "calls": len(rows),
        "booking_calls": len(wanted),
        "booked_calls": sum(r["booked"] for r in wanted),
        "handoffs": sum(r["outcome"] == "Handed to staff" for r in rows),
        "after_hours_calls": sum(r["after_hours"] for r in rows),
        "handled_alone_secs": sum(r["duration_secs"] for r in alone),
        "typical_call_secs": round(median(r["duration_secs"] for r in rows)) if rows else None,
        "median_delay_secs": round(median(delays), 2) if delays else None,
        "measured_turns": len(delays),
        "delay_parts": delay_parts(calls),
        "bookings": bookings_made(since),
        "reasons": reasons_for_calling(calls),
        "by_hour": calls_by_hour(calls),
        "tools": tool_use(calls),
        "follow_ups": follow_ups(calls),
        "rows": rows,
    }


# A run of seven or more digits, however the caller or the model spaced it. Dates are left alone.
_DATE_OR_NUMBER = re.compile(r"\d{4}-\d{2}-\d{2}|(?<!\d)(?:\d[\s\-]?){6,}\d(?!\d)")


def _hide_numbers(text: str) -> str:
    def swap(match: re.Match) -> str:
        found = match.group(0)
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", found):
            return found
        return mask_phone(found) or found

    return _DATE_OR_NUMBER.sub(swap, text)


def redact(value, names: list[str], key: str | None = None):
    """Copy of an event with phone numbers masked and patients' full names shortened."""
    if isinstance(value, dict):
        return {k: redact(v, names, k) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v, names, key) for v in value]
    if not isinstance(value, str):
        return value
    if key == "phone":
        return mask_phone(value) or value
    if key == "patient_name":
        return short_name(value) or value
    for name in names:
        value = re.sub(re.escape(name), short_name(name), value, flags=re.IGNORECASE)
    return _hide_numbers(value)


def _patient_names(call: dict) -> list[str]:
    """Every full name given on the call, longest first so the fullest form is replaced first."""
    names = set()
    for event in _tools(call):
        candidates = [(event.get("arguments") or {}).get("patient_name")]
        candidates += [a.get("patient_name") for a in event["result"].get("appointments") or []]
        names.update(n.strip() for n in candidates if n and len(n.split()) > 1)
    return sorted(names, key=len, reverse=True)


def call_detail(call_id: str) -> dict | None:
    """One call with its transcript, safe to show on the public dashboard."""
    for call in load_calls():
        if call["id"] == call_id:
            names = _patient_names(call)
            events = [
                {**redact({k: v for k, v in e.items() if k not in ("at", "kind")}, names), "at": e["at"], "kind": e["kind"]}
                for e in call["events"]
            ]
            return {**summarise_call(call), "events": events}
    return None


def open_days(count: int = DIARY_DAYS) -> list[str]:
    """The next days the clinic is open, starting today."""
    days, cursor = [], date.today()
    while len(days) < count:
        if cursor.weekday() != 6:
            days.append(cursor.isoformat())
        cursor += timedelta(days=1)
    return days


def diary(day: str | None = None) -> dict:
    """One day's appointment book: every slot for every doctor."""
    days = open_days()
    if day not in days:
        # Open on today unless its last slot has gone, in which case tomorrow is more useful.
        today_is_over = days[0] == date.today().isoformat() and not any(
            slot > datetime.now().strftime("%H:%M") for slot in db.all_slots()
        )
        day = days[1] if today_is_over else days[0]
    doctors = db.list_doctors()
    with db.connect() as conn:
        booked = {
            (r["doctor_id"], r["slot"]): dict(r)
            for r in conn.execute(
                "SELECT id, doctor_id, slot, patient_name, phone FROM appointments"
                " WHERE day = ? AND status = 'booked'",
                (day,),
            )
        }
    slots = db.all_slots()
    now = datetime.now().strftime("%H:%M")
    is_today = day == date.today().isoformat()
    rows = []
    for slot in slots:
        cells = []
        for doctor in doctors:
            appointment = booked.get((doctor["id"], slot))
            if appointment:
                cells.append(
                    {
                        "status": "booked",
                        "appointment_id": appointment["id"],
                        "patient": short_name(appointment["patient_name"]),
                        "phone": mask_phone(appointment["phone"]),
                    }
                )
            else:
                cells.append({"status": "past" if is_today and slot <= now else "free"})
        rows.append(
            {
                "slot": slot,
                "label": datetime.strptime(slot, "%H:%M").strftime("%I:%M %p").lstrip("0"),
                "session": "Morning" if slot < "13:00" else "Evening",
                "cells": cells,
            }
        )
    return {
        "day": day,
        "days": days,
        "doctors": [
            {
                **doctor,
                "booked": sum((doctor["id"], slot) in booked for slot in slots),
                "slots": len(slots),
            }
            for doctor in doctors
        ],
        "rows": rows,
    }
