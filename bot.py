"""The Deskbell voice pipeline. Run `python bot.py -t webrtc` for Pipecat's own test page.

Audio flows: browser mic -> speech to text -> Gemini (with booking tools)
-> text to speech -> browser speaker.
"""

import asyncio
import os
import uuid
from datetime import date

from dotenv import load_dotenv
from loguru import logger
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import TTSSpeakFrame
from pipecat.observers.base_observer import BaseObserver, FramePushed
from pipecat.observers.user_bot_latency_observer import MeasuredFrom, UserBotLatencyObserver
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import WorkerRunner
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frameworks.rtvi import RTVISendTextFrame, RTVIServerMessageFrame
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.services.google.llm import GoogleLLMService
from pipecat.services.groq.stt import GroqSTTService
from pipecat.services.piper.tts import PiperTTSService
from pipecat.services.whisper.stt import WhisperSTTService
from pipecat.transcriptions.language import Language
from pipecat.transports.base_transport import BaseTransport, TransportParams

from clinic import db
from clinic.tools import register_tools, tools_schema

load_dotenv(override=True)

LLM_MODEL = os.getenv("LLM_MODEL", "gemini-3.5-flash-lite")
STT_MODEL = os.getenv("STT_MODEL", "base")
TTS_VOICE = os.getenv("TTS_VOICE", "en_US-amy-medium")
# A public demo must not let one caller hold a line, or the free API quotas, forever.
MAX_CALL_SECONDS = int(os.getenv("MAX_CALL_SECONDS", "480"))

GREETING = f"Hello, thank you for calling {db.CLINIC['name']}. This is {db.ASSISTANT}. How can I help you today?"
TIME_LIMIT_GOODBYE = "This demo call has reached its time limit. Thank you for calling. Goodbye."


def system_prompt() -> str:
    today = date.today()
    doctors = "\n".join(
        f"- id {d['id']}: {d['name']}, {d['specialty']}, fee {d['fee']} rupees"
        for d in db.list_doctors()
    )
    return f"""You are {db.ASSISTANT}, the phone receptionist at {db.CLINIC["name"]}.
Today is {today.strftime("%A")}, {today.isoformat()}.

Doctors:
{doctors}

You are speaking on a voice call, so:
- Keep every reply to one or two short sentences.
- Use plain spoken words. No lists, symbols, emojis or markdown.
- Say times like "5:30 PM" and dates like "Monday the 30th".
- Offer at most three times at once, not the whole list.
- Ask for one piece of information at a time.

What you can do: answer questions about the clinic, and book, cancel or
reschedule appointments using your tools.

Rules:
- Always use the tools for availability and bookings. Never invent a time,
  a doctor or a booking.
- Before booking, collect the doctor, date, time, patient's full name and
  10-digit phone number, then read the details back and wait for a yes.
- Read phone numbers back digit by digit to confirm them.
- Before cancelling or rescheduling, look up the appointment by phone number
  and confirm which one the caller means.
- Never give medical advice or suggest medicines. Offer an appointment instead.
- If the caller describes an emergency, tell them to call 112 or go to the
  nearest hospital now, then use transfer_to_human.
- If you cannot help, or the caller asks for a person, use transfer_to_human.
- If you did not understand something, ask the caller to repeat it."""


def make_stt():
    """Use Groq's hosted Whisper when a key is set, otherwise Whisper on this machine.

    The hosted model is larger and far more accurate, and keeps the CPU free.
    """
    groq_key = os.getenv("GROQ_API_KEY")
    if groq_key:
        logger.info("Speech to text: Groq whisper-large-v3-turbo")
        return GroqSTTService(
            api_key=groq_key,
            # No vocabulary prompt: Whisper repeats the prompt's words back as a
            # transcript whenever it is given silence or background noise.
            settings=GroqSTTService.Settings(model="whisper-large-v3-turbo", language=Language.EN),
        )
    logger.info(f"Speech to text: local Whisper '{STT_MODEL}' (set GROQ_API_KEY for better results)")
    return WhisperSTTService(
        device="cpu",
        compute_type="int8",
        settings=WhisperSTTService.Settings(model=STT_MODEL, language=Language.EN),
    )


class TypedTextLogger(BaseObserver):
    """Log messages the caller types in the browser, which bypass speech recognition."""

    def __init__(self, call_id: str):
        super().__init__()
        self._call_id = call_id
        self._seen: set[str] = set()

    async def on_push_frame(self, data: FramePushed):
        frame = data.frame
        # The same frame is pushed once per processor it passes through.
        if isinstance(frame, RTVISendTextFrame) and frame.msg_id not in self._seen:
            self._seen.add(frame.msg_id)
            db.log_event(self._call_id, "caller", {"text": frame.text, "typed": True})


async def run_bot(transport: BaseTransport, handle_sigint: bool = False):
    call_id = uuid.uuid4().hex[:12]
    db.start_call(call_id)
    logger.info(f"Call {call_id} started")

    stt = make_stt()
    llm = GoogleLLMService(
        api_key=os.environ["GOOGLE_API_KEY"],
        settings=GoogleLLMService.Settings(model=LLM_MODEL, system_instruction=system_prompt()),
    )
    # Piper speaks in under half a second on a laptop CPU. The longer stop timeout
    # keeps a slow sentence from being discarded when the CPU is busy.
    tts = PiperTTSService(
        settings=PiperTTSService.Settings(voice=TTS_VOICE),
        stop_frame_timeout_s=15.0,
    )
    # The first sentence a freshly loaded voice speaks takes several seconds, so
    # speak one silently now instead of making the caller wait for the greeting.
    await asyncio.to_thread(lambda: list(tts._voice.synthesize("Hello.")))

    register_tools(llm, call_id)

    context = LLMContext(tools=tools_schema())
    aggregators = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer()),
    )
    user_aggregator = aggregators.user()
    assistant_aggregator = aggregators.assistant()

    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            user_aggregator,
            llm,
            tts,
            transport.output(),
            assistant_aggregator,
        ]
    )
    latency = UserBotLatencyObserver()
    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
        observers=[latency, TypedTextLogger(call_id)],
    )

    @latency.event_handler("on_latency_breakdown")
    async def on_latency_breakdown(observer, breakdown):
        # Only replies to the caller count; the greeting has no caller turn before it.
        if breakdown.measured_from != MeasuredFrom.USER_SILENCE:
            return
        db.log_event(
            call_id,
            "latency",
            {
                "total_secs": round(breakdown.total_secs, 3),
                "parts": [
                    {"key": c.key, "label": c.label, "secs": round(c.duration_secs, 3)}
                    for c in breakdown.contributions
                ],
            },
        )
        # Lets the caller's page show how quickly each reply came.
        await worker.queue_frame(
            RTVIServerMessageFrame(
                data={"type": "latency", "total_secs": round(breakdown.total_secs, 2)}
            )
        )

    # Fires whenever the caller's words reach the LLM. "on_user_turn_stopped" misses
    # turns whose transcript arrives after the turn has already been closed.
    @user_aggregator.event_handler("on_user_turn_message_added")
    async def on_user_turn_message_added(aggregator, message):
        if message.content:
            db.log_event(call_id, "caller", {"text": message.content})

    @assistant_aggregator.event_handler("on_assistant_turn_stopped")
    async def on_assistant_turn_stopped(aggregator, message):
        if message.content:
            db.log_event(
                call_id,
                "receptionist",
                # An interrupted reply can be cut mid-markup and start with a stray symbol.
                {"text": message.content.lstrip("_*~ "), "interrupted": message.interrupted},
            )

    time_limit: asyncio.Task | None = None

    async def end_at_time_limit():
        await asyncio.sleep(MAX_CALL_SECONDS)
        logger.info(f"Call {call_id} reached the {MAX_CALL_SECONDS}s limit")
        await worker.queue_frames([TTSSpeakFrame(TIME_LIMIT_GOODBYE)])
        await worker.stop_when_done()

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        nonlocal time_limit
        time_limit = asyncio.create_task(end_at_time_limit())
        await worker.queue_frames(
            [
                RTVIServerMessageFrame(
                    data={"type": "call", "id": call_id, "max_seconds": MAX_CALL_SECONDS}
                ),
                TTSSpeakFrame(GREETING),
            ]
        )

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        await worker.cancel()

    runner = WorkerRunner(handle_sigint=handle_sigint)
    await runner.add_workers(worker)
    try:
        await runner.run()
    finally:
        if time_limit:
            time_limit.cancel()
        db.end_call(call_id)
        logger.info(f"Call {call_id} ended")


async def bot(runner_args: RunnerArguments):
    """Entry point for Pipecat's own test page (`python bot.py -t webrtc`).

    The real site is served by server.py; this is kept for debugging the pipeline.
    """
    db.init_db()
    transport = await create_transport(
        runner_args,
        {"webrtc": lambda: TransportParams(audio_in_enabled=True, audio_out_enabled=True)},
    )
    await run_bot(transport, handle_sigint=runner_args.handle_sigint)


def run_at_full_speed() -> None:
    """Stop Windows from slowing this process down as a background task.

    Windows 11 runs programs without a visible window at reduced speed, mostly on
    the efficiency cores. That made the local voice take seconds per sentence
    during a call. Raising the priority and opting out of power throttling
    halved the time per sentence in testing.
    """
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes

    class PowerThrottling(ctypes.Structure):
        _fields_ = [
            ("Version", wintypes.ULONG),
            ("ControlMask", wintypes.ULONG),
            ("StateMask", wintypes.ULONG),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.SetProcessInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    process = kernel32.GetCurrentProcess()
    above_normal_priority = 0x00008000
    process_power_throttling = 4
    # ControlMask 1 = execution speed; StateMask 0 = never throttle it.
    state = PowerThrottling(1, 0x1, 0)
    raised = kernel32.SetPriorityClass(process, above_normal_priority)
    unthrottled = kernel32.SetProcessInformation(
        process, process_power_throttling, ctypes.byref(state), ctypes.sizeof(state)
    )
    logger.info(f"Full-speed mode: priority raised={bool(raised)}, throttling off={bool(unthrottled)}")


if __name__ == "__main__":
    import sys

    from pipecat.runner.run import main

    # Pipecat's startup banner uses characters the default Windows encoding rejects.
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    run_at_full_speed()

    main()
