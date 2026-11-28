from datetime import date, timedelta

import pytest

from clinic import db, tools


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()


def next_open_day(offset: int = 1) -> str:
    day = date.today() + timedelta(days=offset)
    while day.weekday() == 6:
        day += timedelta(days=1)
    return day.isoformat()


def next_sunday() -> str:
    day = date.today() + timedelta(days=1)
    while day.weekday() != 6:
        day += timedelta(days=1)
    return day.isoformat()


def book(day: str, time: str = "10:00", phone: str = "9876543210") -> dict:
    return tools.book_appointment(1, day, time, "Asha Verma", phone)


def test_lists_three_doctors():
    assert len(tools.list_doctors()["doctors"]) == 3


def test_free_day_has_twelve_slots():
    slots = tools.find_slots(1, next_open_day())
    assert len(slots["morning"]) == 6 and len(slots["evening"]) == 6


def test_booking_removes_the_slot():
    day = next_open_day()
    result = book(day)
    assert result["ok"] and result["time"] == "10:00 AM"
    assert "10:00 AM" not in tools.find_slots(1, day)["morning"]


def test_double_booking_is_refused_with_alternatives():
    day = next_open_day()
    book(day)
    second = book(day, phone="9123456780")
    assert not second["ok"] and second["free_times"]


def test_same_slot_is_free_for_another_doctor():
    day = next_open_day()
    book(day)
    assert tools.book_appointment(2, day, "10:00", "Ravi Shah", "9123456780")["ok"]


def test_spoken_time_formats_are_accepted():
    assert book(next_open_day(), "5:30 PM")["time"] == "5:30 PM"


def test_time_outside_clinic_hours_is_refused():
    assert not book(next_open_day(), "14:00")["ok"]


def test_sunday_and_past_dates_are_refused():
    assert not book(next_sunday())["ok"]
    assert not book((date.today() - timedelta(days=1)).isoformat())["ok"]


def test_short_phone_number_is_refused():
    assert not book(next_open_day(), phone="12345")["ok"]


def test_phone_number_punctuation_is_ignored():
    book(next_open_day(), phone="98765-43210")
    assert len(tools.find_appointments("9876543210")["appointments"]) == 1


def test_cancel_frees_the_slot():
    day = next_open_day()
    appointment_id = book(day)["appointment_id"]
    assert tools.cancel_appointment(appointment_id)["ok"]
    assert not tools.cancel_appointment(appointment_id)["ok"]
    assert "10:00 AM" in tools.find_slots(1, day)["morning"]


def test_reschedule_moves_the_booking():
    day, new_day = next_open_day(1), next_open_day(3)
    appointment_id = book(day)["appointment_id"]
    assert tools.reschedule_appointment(appointment_id, new_day, "11:00")["ok"]
    assert "10:00 AM" in tools.find_slots(1, day)["morning"]
    assert "11:00 AM" not in tools.find_slots(1, new_day)["morning"]


def test_reschedule_onto_a_taken_slot_is_refused():
    day = next_open_day()
    book(day, "10:00")
    other = book(day, "10:30", phone="9123456780")["appointment_id"]
    assert not tools.reschedule_appointment(other, day, "10:00")["ok"]


def test_bad_arguments_return_an_error_instead_of_crashing():
    assert not tools.run_tool("find_slots", {"doctor_id": "abc", "date": "x"})["ok"]
    assert not tools.run_tool("book_appointment", {"doctor_id": 1})["ok"]
