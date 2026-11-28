# Deskbell

The AI front desk that always picks up: a voice receptionist for clinics, shown
here running for a made-up practice, Sunrise Family Clinic.

Asha is a voice agent you call from the browser. She answers questions about a
clinic and books, reschedules and cancels appointments by calling tools against a
real database. The call page shows her work as it happens: the transcript, each
action she takes, and an appointment slip that fills in when the booking is saved.
Every call is logged, and a dashboard shows what happened and where each second
of reply delay went.

It runs on free tiers and a laptop CPU with no GPU.

![A call in progress: the orb, the live transcript and a stamped appointment slip](docs/screenshots/02-live-call.png)

## What it can do

- Answer questions about opening hours, doctors, fees and location.
- Find free slots, then book after reading the details back and getting a yes.
- Look up a booking by phone number, then reschedule or cancel it.
- Refuse medical advice, send emergencies to 112, and hand off to staff.
- Be interrupted mid-sentence, like a person on the phone.

## A call, step by step

**1. The caller opens the page and starts a call.** The top of the page shows that
Asha is answering even though the front desk is closed, and how many lines are free.

![The call page before a call](docs/screenshots/01-call-page.png)

**2. Asha listens, thinks, acts and speaks.** The four steps under the orb light up
in turn. Each action she takes appears in the conversation in plain language, and
the appointment slip fills in and is stamped the moment the booking is saved. (The
picture at the top of this page shows this state with sample data.)

**3. The clinic sees what happened.** The dashboard opens on what needs a person:
who to ring back, the appointment book, and when patients call.

![The clinic dashboard overview](docs/screenshots/03-dashboard-overview.png)

**4. Any call can be read back.** Each transcript shows what was said, every tool
call with its arguments and result, and whether the caller was interrupted.

![The calls list and one call's transcript](docs/screenshots/04-call-transcript.png)

**5. Engineers get the agent's numbers.** Reply delay by step, call length, and how
often each action ran and was refused by the booking rules.

![Agent performance](docs/screenshots/05-agent-performance.png)

## How it works

```mermaid
flowchart LR
    Mic[Browser microphone] -->|WebRTC| VAD[Voice activity and turn detection]
    VAD --> STT[Speech to text<br>Groq Whisper large v3 turbo]
    STT --> LLM[Gemini 3.5 Flash Lite<br>with booking tools]
    LLM <--> Tools[Clinic tools<br>SQLite]
    LLM --> TTS[Text to speech<br>Piper, local]
    TTS -->|WebRTC| Speaker[Browser speaker]
    LLM -.-> Log[(Call log)]
    Log --> Dash[Dashboard]
```

| Part | Choice | Why |
|---|---|---|
| Pipeline | [Pipecat](https://github.com/pipecat-ai/pipecat) 1.17 | Handles streaming audio, turn-taking and interruptions |
| Speech to text | Groq-hosted Whisper large v3 turbo | A local model was too slow and too inaccurate on a CPU (see below) |
| LLM | Gemini 3.5 Flash Lite | Fast first token, reliable tool calling, free tier |
| Text to speech | Piper, running locally | No rate limit, and under 0.2 s to first audio |
| Storage | SQLite | Doctors, appointments and the call log in one file |
| Call page | Vanilla JavaScript on Pipecat's browser client, built with Vite | Full control of the experience; no framework needed for one page |
| Server | FastAPI | One process serves the call page, the dashboard, the data APIs and WebRTC signalling |

The agent never invents a time or a booking. Availability and bookings only come
from tools, and each tool validates its input (clinic hours, Sundays, past dates,
double bookings, phone number length) and returns an error the model can recover
from.

## Measured latency

From one booking call on an Intel i5-12450H laptop (no GPU), time to first output
per step:

| Step | Median |
|---|---|
| Speech to text (10 turns) | 0.65 s |
| LLM first token (21 requests) | 0.79 s |
| Text to speech first audio (18 sentences) | 0.09 s |

End to end, from the caller going quiet to the agent starting to speak, an early
reading is about 2 seconds. That figure comes from only two measured turns; the
dashboard keeps a running median as more calls are made.

## Problems found and fixed

These came from testing with a real voice, and each was diagnosed from logs
before changing anything.

| Symptom | Cause | Fix | Result |
|---|---|---|---|
| Agent connected but never spoke | The local voice took 6 to 10 s per sentence; the pipeline discards audio that takes over 3 s | Switched to Piper and raised the limit | Audio plays |
| Replies arrived late and words were misheard ("timings" became "techniques") | Whisper base on CPU took 4 to 14 s per turn | Moved speech to text to Groq's hosted large model | 0.65 s per turn |
| Phantom caller lines such as "Doctor, physician." | A vocabulary prompt given to Whisper, which it repeats back on silence or noise | Removed the prompt | Phantom lines gone |
| Voice paused between sentences | Windows 11 was running the windowless server process at reduced speed | Raise process priority and opt out of power throttling at startup | Voice first audio 1.6 s to 0.09 s |
| Dashboard transcripts missing caller lines | Logged from an event that misses late transcripts, and typed messages bypass it | Log from the context-write event, plus an observer for typed text | Complete transcripts |

## Call page

- An orb that moves with whoever is speaking, and says whether Asha is listening, thinking or speaking.
- A live transcript with each tool call shown in plain language, expandable to the raw arguments and result.
- An appointment slip that fills in as details are collected and is stamped when the booking is saved.
- How long each reply took, a mute button, and a text box for noisy rooms.
- Limits for a public demo: two calls at once and eight minutes per call, both configurable.

## Dashboard

`/dashboard` is written for the clinic's front desk first and for engineers second.

- **Overview**: calls answered, appointments booked and the fees they represent,
  booking completion, and phone time handled without staff.
- **Callers to ring back**: anyone who asked for a person or looked at slots and
  left without booking, with the reason and a button to tick them off.
- **Appointment book**: every slot for every doctor over the next six open days,
  with how full each doctor is.
- **Demand**: calls by hour against the hours the desk is staffed, what callers
  wanted, and bookings by doctor.
- **Calls**: every call, filterable by outcome and searchable by patient, with the
  full transcript and each tool call and result.
- **Agent performance**: reply delay broken down by step, typical call length,
  and how often each action ran and was refused.

Names are shortened and phone numbers partly hidden, because the demo page is
public. A real clinic would need full details behind a staff login.

## Run it

Requires Python 3.11.

```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env
```

Put a Gemini key (aistudio.google.com) and a Groq key (console.groq.com) in
`.env`. Without the Groq key the agent falls back to a local Whisper model, which
is much slower on a CPU.

Build the call page once (requires Node 20), then start the server:

```
cd web
npm install
npm run build
cd ..
.venv\Scripts\python server.py
```

Open http://localhost:7860 for the call page and http://localhost:7860/dashboard
for the dashboard. The first call downloads the voice and turn-detection models.

## Tests

```
.venv\Scripts\python -m pytest
```

29 tests cover the booking rules and the dashboard's numbers. The voice pipeline
itself is tested by hand.

## Layout

| File | What it holds |
|---|---|
| `server.py` | The web server: pages, data APIs, WebRTC signalling and call limits |
| `clinic.json` | Everything specific to one clinic: names, doctors, fees and hours |
| `bot.py` | The voice pipeline, the agent's instructions and call logging |
| `web/` | The call page (`index.html`, `src/main.js`, `src/style.css`) |
| `clinic/tools.py` | The actions the agent can take and their schemas |
| `clinic/db.py` | Doctors, appointments and the call log |
| `clinic/stats.py` | The dashboard's numbers |
| `dashboard.html` | The dashboard page |
| `tests/` | Tests for the booking rules and statistics |

## Limits

- English only.
- One clinic at a time, set in `clinic.json`. The Sunday closure, rupee fees and the 112 emergency number are still fixed in code.
- Tested by one speaker on one laptop.
- No real phone number; calls are made from the browser.
- Reply delay is measured for spoken turns only, not typed ones.
- The full-speed setting is Windows-specific.

## Next

- Hindi and mixed Hindi-English calls.
- An evaluation set of scripted calls with expected outcomes, run on every change.
- A public deployment with a real phone number.

## Author

Built by [Nikhil Bansal](https://github.com/NikhilBansal28).

## License

Released under the [MIT License](LICENSE).
