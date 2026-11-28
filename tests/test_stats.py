from datetime import date, datetime, timedelta

import pytest

from clinic import db, stats


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()


def tool(call_id: str, name: str, ok: bool = True):
    db.log_event(call_id, "tool", {"name": name, "arguments": {}, "result": {"ok": ok}})


def delay(call_id: str, total: float, **parts: float):
    db.log_event(
        call_id,
        "latency",
        {
            "total_secs": total,
            "parts": [{"key": k, "label": k.title(), "secs": v} for k, v in parts.items()],
        },
    )


def test_calls_without_events_are_left_out():
    db.start_call("empty")
    assert stats.overview()["calls"] == 0


def test_booking_completion_counts_only_calls_that_asked_for_slots():
    for call_id in ("booked", "gave_up", "enquiry"):
        db.start_call(call_id)
    tool("booked", "find_slots")
    tool("booked", "book_appointment")
    tool("gave_up", "find_slots")
    tool("gave_up", "book_appointment", ok=False)
    tool("enquiry", "get_clinic_info")

    result = stats.overview()
    assert (result["calls"], result["booking_calls"], result["booked_calls"]) == (3, 2, 1)
    outcomes = {r["id"]: r["outcome"] for r in result["rows"]}
    assert outcomes == {"booked": "Booked", "gave_up": "Enquiry only", "enquiry": "Enquiry only"}


def test_handoff_is_counted_and_a_booking_outranks_it():
    db.start_call("handoff")
    db.start_call("both")
    tool("handoff", "transfer_to_human")
    tool("both", "transfer_to_human")
    tool("both", "book_appointment")

    result = stats.overview()
    outcomes = {r["id"]: r["outcome"] for r in result["rows"]}
    assert outcomes == {"handoff": "Handed to staff", "both": "Booked"}
    assert result["handoffs"] == 1


def test_delay_is_the_median_across_turns_with_parts_largest_first():
    db.start_call("a")
    delay("a", 1.0, transcription=0.6, llm_inference=0.4)
    delay("a", 2.0, transcription=0.8, llm_inference=1.2)
    delay("a", 3.0, transcription=1.0, llm_inference=2.0)

    result = stats.overview()
    assert result["median_delay_secs"] == 2.0 and result["measured_turns"] == 3
    assert [(p["key"], p["median_secs"]) for p in result["delay_parts"]] == [
        ("llm_inference", 1.2),
        ("transcription", 0.8),
    ]


def test_a_step_repeated_within_one_turn_is_added_up():
    db.start_call("a")
    db.log_event(
        "a",
        "latency",
        {
            "total_secs": 1.0,
            "parts": [
                {"key": "llm_inference", "label": "LLM", "secs": 0.3},
                {"key": "llm_inference", "label": "LLM", "secs": 0.5},
            ],
        },
    )
    assert stats.overview()["delay_parts"][0]["median_secs"] == 0.8


def test_call_detail_returns_events_in_order_and_none_for_unknown_ids():
    db.start_call("a")
    db.log_event("a", "caller", {"text": "Hello"})
    db.log_event("a", "receptionist", {"text": "Hi", "interrupted": False})

    detail = stats.call_detail("a")
    assert [e["kind"] for e in detail["events"]] == ["caller", "receptionist"]
    assert detail["caller_turns"] == 1
    assert stats.call_detail("missing") is None


def test_private_details_are_partly_hidden():
    assert stats.mask_phone("98765-43210") == "•••• 3210"
    assert stats.mask_phone("12") is None
    assert stats.short_name("Rahul Kumar Sharma") == "Rahul S."
    assert stats.short_name("Asha") == "Asha"


def test_a_call_that_asked_for_a_person_needs_a_call_back_until_handled():
    db.start_call("a")
    db.log_event(
        "a",
        "tool",
        {"name": "transfer_to_human", "arguments": {"reason": "Billing dispute"}, "result": {"ok": True}},
    )
    (item,) = stats.overview()["follow_ups"]
    assert (item["kind"], item["note"], item["handled"]) == ("Asked for a person", "Billing dispute", False)

    stats.set_handled(item["key"], True)
    assert stats.overview()["follow_ups"][0]["handled"] is True
    stats.set_handled(item["key"], False)
    assert stats.overview()["follow_ups"][0]["handled"] is False


def test_a_caller_who_looked_at_slots_but_did_not_book_needs_a_call_back():
    db.start_call("a")
    db.start_call("b")
    db.log_event(
        "a",
        "tool",
        {"name": "find_slots", "arguments": {"doctor_id": 2, "date": "2026-12-01"}, "result": {"ok": True}},
    )
    tool("b", "find_slots")
    tool("b", "book_appointment")

    (item,) = stats.overview()["follow_ups"]
    assert item["kind"] == "Left without booking"
    assert item["note"] == "Looked at Dr. Vikram Mehta on Tue 1 Dec but didn't book."


def test_moving_a_booking_is_not_a_missed_booking():
    db.start_call("a")
    tool("a", "find_appointments")
    tool("a", "find_slots")
    tool("a", "reschedule_appointment")

    result = stats.overview()
    assert result["follow_ups"] == [] and result["booking_calls"] == 0
    assert result["rows"][0]["outcome"] == "Rescheduled"


def test_reasons_count_each_call_under_what_it_asked_for():
    for call_id in ("book", "info", "chat"):
        db.start_call(call_id)
    tool("book", "list_doctors")
    tool("book", "find_slots")
    tool("info", "get_clinic_info")
    db.log_event("chat", "caller", {"text": "Hello"})

    reasons = {r["label"]: r["calls"] for r in stats.overview()["reasons"]}
    assert reasons == {"Book an appointment": 1, "Ask about the clinic": 1, "Something else": 1}


def test_bookings_and_fees_come_from_the_appointment_book():
    day = stats.open_days()[1]
    first = db.book(2, day, "10:00", "Rahul Sharma", "9876543210")
    db.book(2, day, "10:30", "Meera Nair", "9123456780")
    db.book(1, day, "10:00", "Arun Das", "9000000001")
    db.cancel(first)

    made = stats.overview()["bookings"]
    assert (made["appointments"], made["fees"], made["cancelled"]) == (2, 800 + 500, 1)
    assert made["by_doctor"][0]["booked"] == 1


def test_diary_shows_every_slot_and_hides_private_details():
    day = stats.open_days()[1]
    db.book(2, day, "10:30", "Rahul Sharma", "9876543210")

    diary = stats.diary(day)
    assert len(diary["rows"]) == 12 and len(diary["days"]) == 6
    row = next(r for r in diary["rows"] if r["slot"] == "10:30")
    assert row["cells"][1] == {
        "status": "booked",
        "appointment_id": 1,
        "patient": "Rahul S.",
        "phone": "•••• 3210",
    }
    assert row["cells"][0] == {"status": "free"}
    assert [d["booked"] for d in diary["doctors"]] == [0, 1, 0]


def test_diary_falls_back_to_today_for_a_day_it_does_not_cover():
    assert stats.diary("1999-01-01")["day"] in stats.open_days()[:2]
    assert all(date.fromisoformat(d).weekday() != 6 for d in stats.open_days())


def test_period_leaves_out_older_calls():
    db.start_call("new")
    tool("new", "get_clinic_info")
    with db.connect() as conn:
        old = (date.today() - timedelta(days=10)).isoformat() + "T10:00:00"
        conn.execute("INSERT INTO calls (id, started_at) VALUES ('old', ?)", (old,))
    tool("old", "get_clinic_info")

    assert stats.overview()["calls"] == 2
    assert stats.overview(days=7)["calls"] == 1
    assert stats.overview(days=1)["calls"] == 1


def test_desk_status_says_when_staffing_next_changes():
    saturday = date(2026, 11, 28)
    at = lambda hour, minute=0, day=saturday: datetime(day.year, day.month, day.day, hour, minute)  # noqa: E731

    assert stats.desk_status(at(11)) == {"open": True, "label": "Desk staffed until 1 PM"}
    assert stats.desk_status(at(14)) == {"open": False, "label": "Desk closed, opens at 5 PM"}
    assert stats.desk_status(at(9, day=date(2026, 11, 27)))["label"] == "Desk closed, opens at 10 AM"
    assert stats.desk_status(at(21, day=date(2026, 11, 27)))["label"] == "Desk closed, opens tomorrow at 10 AM"
    # Saturday night: Sunday is closed, so the next opening is Monday.
    assert stats.desk_status(at(21)) == {"open": False, "label": "Desk closed, opens Monday at 10 AM"}


def test_transcripts_hide_phone_numbers_and_full_names_but_keep_dates():
    db.start_call("a")
    db.log_event("a", "caller", {"text": "It is for Rahul Sharma, 98765 43210."})
    db.log_event(
        "a",
        "tool",
        {
            "name": "book_appointment",
            "arguments": {"patient_name": "Rahul Sharma", "phone": "9876543210", "date": "2026-11-30"},
            "result": {"ok": True, "date": "2026-11-30", "fee": 800},
        },
    )
    db.log_event("a", "receptionist", {"text": "Booking for Rahul Sharma, number 9-8-7-6-5-4-3-2-1-0.", "interrupted": False})

    caller, booked, reply = stats.call_detail("a")["events"]
    assert caller["text"] == "It is for Rahul S., •••• 3210."
    assert booked["arguments"] == {"patient_name": "Rahul S.", "phone": "•••• 3210", "date": "2026-11-30"}
    assert booked["result"] == {"ok": True, "date": "2026-11-30", "fee": 800}
    assert reply["text"] == "Booking for Rahul S., number •••• 3210."
    assert [e["kind"] for e in (caller, booked, reply)] == ["caller", "tool", "receptionist"]
