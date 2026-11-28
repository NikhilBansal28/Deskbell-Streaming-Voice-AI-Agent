"""The actions the receptionist can take, and their descriptions for the LLM.

Each action is a plain function that returns a dict, so it can be tested without
any voice or LLM code. `register_tools` connects them to a Pipecat LLM service.
"""

import re
from datetime import datetime

from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema
from pipecat.processors.frameworks.rtvi import RTVIServerMessageFrame
from pipecat.services.llm_service import FunctionCallParams

from clinic import db


def _clean_phone(phone: str) -> str:
    return re.sub(r"\D", "", str(phone))


def _clean_slot(value: str) -> str | None:
    """Accept '17:30', '5:30 PM' or '5 pm' and return 24-hour HH:MM."""
    text = str(value).strip().upper().replace(".", "")
    for fmt in ("%H:%M", "%I:%M %p", "%I:%M%p", "%I %p", "%I%p"):
        try:
            return datetime.strptime(text, fmt).strftime("%H:%M")
        except ValueError:
            continue
    return None


def _spoken(slot: str) -> str:
    return datetime.strptime(slot, "%H:%M").strftime("%I:%M %p").lstrip("0")


def _check_slot(doctor_id: int, day: str, slot_text: str) -> tuple[str | None, dict | None]:
    """Validate doctor, day and time. Returns (slot, None) or (None, error)."""
    if not db.get_doctor(doctor_id):
        return None, {"ok": False, "error": "No doctor has that id. Call list_doctors."}
    _, problem = db.check_day(day)
    if problem:
        return None, {"ok": False, "error": problem}
    slot = _clean_slot(slot_text)
    free = db.free_slots(doctor_id, day)
    if slot is None or slot not in free:
        return None, {
            "ok": False,
            "error": "That time is not available.",
            "free_times": [_spoken(s) for s in free[:6]],
        }
    return slot, None


def get_clinic_info() -> dict:
    return {"ok": True, **db.CLINIC}


def list_doctors() -> dict:
    return {"ok": True, "doctors": db.list_doctors()}


def find_slots(doctor_id: int, date: str) -> dict:
    doctor_id = int(doctor_id)
    if not db.get_doctor(doctor_id):
        return {"ok": False, "error": "No doctor has that id. Call list_doctors."}
    _, problem = db.check_day(date)
    if problem:
        return {"ok": False, "error": problem}
    free = db.free_slots(doctor_id, date)
    return {
        "ok": True,
        "date": date,
        "morning": [_spoken(s) for s in free if s < "13:00"],
        "evening": [_spoken(s) for s in free if s >= "13:00"],
    }


def book_appointment(doctor_id: int, date: str, time: str, patient_name: str, phone: str) -> dict:
    doctor_id = int(doctor_id)
    phone = _clean_phone(phone)
    if len(phone) != 10:
        return {"ok": False, "error": "The phone number must have 10 digits. Ask again."}
    if not str(patient_name).strip():
        return {"ok": False, "error": "The patient's name is missing."}
    slot, error = _check_slot(doctor_id, date, time)
    if error:
        return error
    appointment_id = db.book(doctor_id, date, slot, str(patient_name).strip(), phone)
    if appointment_id is None:
        return {"ok": False, "error": "That time was just taken. Offer another time."}
    doctor = db.get_doctor(doctor_id)
    return {
        "ok": True,
        "appointment_id": appointment_id,
        "doctor": doctor["name"],
        "date": date,
        "time": _spoken(slot),
        "fee": doctor["fee"],
    }


def find_appointments(phone: str) -> dict:
    rows = db.appointments_for_phone(_clean_phone(phone))
    for row in rows:
        row["time"] = _spoken(row.pop("slot"))
    return {"ok": True, "appointments": rows}


def cancel_appointment(appointment_id: int) -> dict:
    if db.cancel(int(appointment_id)):
        return {"ok": True}
    return {"ok": False, "error": "No active appointment has that id."}


def reschedule_appointment(appointment_id: int, new_date: str, new_time: str) -> dict:
    appointment = db.get_appointment(int(appointment_id))
    if not appointment:
        return {"ok": False, "error": "No active appointment has that id."}
    slot, error = _check_slot(appointment["doctor_id"], new_date, new_time)
    if error:
        return error
    if not db.reschedule(appointment["id"], new_date, slot):
        return {"ok": False, "error": "That time was just taken. Offer another time."}
    return {"ok": True, "date": new_date, "time": _spoken(slot)}


def transfer_to_human(reason: str) -> dict:
    return {
        "ok": True,
        "message": "Staff have been notified and will call the patient back shortly.",
    }


_DATE = {"type": "string", "description": "Date as YYYY-MM-DD."}
_TIME = {"type": "string", "description": "Time such as 17:30 or 5:30 PM."}
_DOCTOR = {"type": "integer", "description": "Doctor id from list_doctors."}
_APPOINTMENT = {"type": "integer", "description": "Appointment id from find_appointments."}
_PHONE = {"type": "string", "description": "The patient's 10-digit phone number."}

TOOLS = [
    (
        get_clinic_info,
        "Get the clinic's address, phone number, opening hours and payment methods.",
        {},
    ),
    (list_doctors, "List the clinic's doctors with their id, specialty and fee.", {}),
    (
        find_slots,
        "List the free appointment times for one doctor on one date.",
        {"doctor_id": _DOCTOR, "date": _DATE},
    ),
    (
        book_appointment,
        "Book an appointment. Only call this after the caller has confirmed the "
        "doctor, date, time, name and phone number.",
        {
            "doctor_id": _DOCTOR,
            "date": _DATE,
            "time": _TIME,
            "patient_name": {"type": "string", "description": "The patient's full name."},
            "phone": _PHONE,
        },
    ),
    (
        find_appointments,
        "Find a patient's upcoming appointments by phone number. Use this before "
        "cancelling or rescheduling.",
        {"phone": _PHONE},
    ),
    (
        cancel_appointment,
        "Cancel an appointment. Only call this after the caller has confirmed.",
        {"appointment_id": _APPOINTMENT},
    ),
    (
        reschedule_appointment,
        "Move an appointment to a new date and time with the same doctor.",
        {"appointment_id": _APPOINTMENT, "new_date": _DATE, "new_time": _TIME},
    ),
    (
        transfer_to_human,
        "Hand the caller to clinic staff. Use for emergencies, medical questions, "
        "complaints, billing disputes, or when the caller asks for a person.",
        {"reason": {"type": "string", "description": "Why the caller needs a person."}},
    ),
]

FUNCTIONS = {fn.__name__: fn for fn, _, _ in TOOLS}


def tools_schema() -> ToolsSchema:
    return ToolsSchema(
        standard_tools=[
            FunctionSchema(
                name=fn.__name__,
                description=description,
                properties=properties,
                required=list(properties),
            )
            for fn, description, properties in TOOLS
        ]
    )


def run_tool(name: str, arguments: dict) -> dict:
    """Run one action by name. Bad arguments come back as an error, not a crash."""
    try:
        return FUNCTIONS[name](**arguments)
    except (TypeError, ValueError) as exc:
        return {"ok": False, "error": f"Invalid arguments: {exc}"}


def register_tools(llm, call_id: str) -> None:
    """Connect every action to the LLM and log each use against the call."""

    async def handle(params: FunctionCallParams):
        arguments = dict(params.arguments)
        result = run_tool(params.function_name, arguments)
        db.log_event(
            call_id,
            "tool",
            {"name": params.function_name, "arguments": arguments, "result": result},
        )
        # Show the action on the caller's page as it happens.
        await params.llm.push_frame(
            RTVIServerMessageFrame(
                data={
                    "type": "tool",
                    "name": params.function_name,
                    "arguments": arguments,
                    "result": result,
                }
            )
        )
        await params.result_callback(result)

    for name in FUNCTIONS:
        llm.register_function(name, handle)
