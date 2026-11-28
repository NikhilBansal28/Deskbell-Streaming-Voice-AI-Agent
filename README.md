<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/logo-dark.svg">
    <img src="docs/logo.svg" alt="Deskbell" width="230">
  </picture>
</p>

# Deskbell

**A voice AI front desk for clinics.** The receptionist that always picks up.

![Python 3.11](https://img.shields.io/badge/python-3.11-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)
![Built with Pipecat](https://img.shields.io/badge/built%20with-Pipecat-0b6e6e)
![Voice over WebRTC](https://img.shields.io/badge/voice-WebRTC-6f42c1)

A patient calls from the browser and talks the way they would on the phone. Deskbell's
receptionist answers questions about the clinic and books, moves and cancels appointments in
a real appointment book, by calling tools that enforce the clinic's rules. The clinic gets a
dashboard of what happened on every call and who needs a person to ring them back.

It is shown here running for a made-up practice, Sunrise Family Clinic, with a receptionist
called Asha. It runs on free API tiers and a laptop with no GPU.

![A call in progress: the orb, the live transcript and a stamped appointment slip](docs/screenshots/02-live-call.png)

## Contents

- [Why](#why)
- [The demo: Sunrise Family Clinic](#the-demo-sunrise-family-clinic)
- [Features](#features)
- [Quick start](#quick-start)
- [A call, step by step](#a-call-step-by-step)
- [Use it for your own clinic](#use-it-for-your-own-clinic)
- [How it works](#how-it-works)
- [Results](#results)
- [Problems found and fixed](#problems-found-and-fixed)
- [Configuration](#configuration)
- [HTTP API](#http-api)
- [Project layout](#project-layout)
- [Development](#development)
- [Privacy and safety](#privacy-and-safety)
- [Limitations](#limitations)
- [Roadmap](#roadmap)
- [Author](#author)
- [License](#license)

## Why

A small clinic's phone is answered only when someone is free and the desk is open. Calls
that come during a consultation, at lunch or after closing are missed, and a missed call is
often a missed appointment. In this project's own test calls, 9 of 12 came outside the hours
the demo clinic's desk is staffed.

Deskbell answers every call. It handles the routine ones end to end (timings, fees, booking,
rescheduling, cancelling) and passes the rest to staff with the reason attached, so the
front desk spends its time on the callers who need a person.

## The demo: Sunrise Family Clinic

Deskbell needs a clinic to work for, so the demo comes with one. Sunrise Family Clinic is a
made-up neighbourhood practice with three doctors, two sessions a day and a front desk that
goes home at 8 PM. Nothing about it is real, and all of it is defined in
[clinic.json](clinic.json).

| | |
| --- | --- |
| **Where** | 14 Lake Road, Sector 21, near City Mall |
| **Open** | Monday to Saturday, 10 AM to 1 PM and 5 PM to 8 PM. Closed on Sunday |
| **Appointments** | 30-minute slots, bookable up to 30 days ahead |
| **Payment** | Cash, UPI and cards |
| **On the phone** | Asha, the AI receptionist, day and night |

| Doctor | Specialty | Fee |
| --- | --- | --- |
| Dr. Anita Rao | General Physician | ₹500 |
| Dr. Vikram Mehta | Dermatologist | ₹800 |
| Dr. Sara Khan | Pediatrician | ₹700 |

### One call from the test log

> **Saturday, 9:35 PM.** The desk closed an hour and a half ago and is shut all of Sunday.
> Someone calls anyway.
>
> Asha picks up. They ask about timings, then for an appointment. She lists the three
> doctors, opens Dr. Rao's diary for Monday, and offers 11:00, 11:30 or 12:30. They take
> 11:00. She asks for a name and a phone number, reads the booking back, waits for a yes,
> and saves it.
>
> **One minute and 56 seconds, four tool calls, one appointment** in Monday's book. When the
> desk opens at 10 AM, it is already there.

That is a real entry in this project's call log: a test call made by the author, typed
rather than spoken. Without Deskbell, that caller reaches a closed clinic and has to try
again on Monday morning.

## Features

| | |
| --- | --- |
| **Voice calls in the browser** | Low-delay, two-way audio over WebRTC. The caller can interrupt mid-sentence, as on a real phone line |
| **Books through tools, not guesses** | Availability and bookings only ever come from eight tools backed by the appointment book. The model is told never to state a time or a booking it did not get from a tool |
| **Rules enforced in code** | Every tool validates its input: clinic hours, the weekly closure, past dates, the booking window, double bookings and phone number length. A refused action returns an error the model can recover from |
| **Confirm before saving** | The receptionist collects the doctor, date, time, name and phone number, reads them back, and books only after a yes |
| **Knows its limits** | No medical advice, emergencies are sent to the emergency number, and anything it cannot handle is handed to staff with the reason |
| **Live call page** | An orb that moves with the speaker, a transcript with each action in plain language, a four-step indicator (hears, thinks, acts, speaks) and an appointment slip that is stamped when the booking is saved |
| **Typed fallback** | A caller in a noisy room can type instead of speaking, in the same conversation |
| **Clinic dashboard** | Calls answered, appointments and the fees they represent, booking completion, the appointment book for the next six open days, demand by hour, and what callers wanted |
| **Call-back list** | Callers who asked for a person or left without booking, each with the reason and a button to tick them off |
| **Transcripts with privacy masking** | Every call can be read back with each tool call and result. Phone numbers and full names are masked on the dashboard |
| **Latency, measured per turn** | Each reply's delay is broken down by step (endpointing, transcription, LLM, speech) and shown on the dashboard |
| **One settings file per clinic** | Names, doctors, fees and hours live in `clinic.json`. A different clinic is a different file, not a code change |
| **Demo limits** | Caps on simultaneous calls and call length protect a free API quota when the page is public |
| **Free to run** | Gemini and Groq free tiers for the model and speech recognition; the voice is synthesised locally |

## Quick start

**Requirements:** Python 3.11, Node 20, a free API key from
[Google AI Studio](https://aistudio.google.com/apikey), and a free key from
[Groq](https://console.groq.com/keys) (recommended).

```bash
git clone https://github.com/NikhilBansal28/Deskbell-Agentic-Voice-Receptionist.git
cd Deskbell-Agentic-Voice-Receptionist
python -m venv .venv
.venv\Scripts\activate              # macOS and Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                # then put your keys in GOOGLE_API_KEY and GROQ_API_KEY
```

Build the call page once, then start the server:

```bash
cd web && npm install && npm run build && cd ..
python server.py                    # open http://localhost:7860
```

Press **Start call**, allow the microphone, and talk. The first call downloads the voice and
turn-detection models, so it takes longer to connect. The dashboard is at
http://localhost:7860/dashboard.

### Things to try

| Say | What it shows |
| --- | --- |
| "What are your timings?" | A question answered from the clinic's details, through a tool |
| "I'd like to see the skin doctor on Monday." | Free slots read from the appointment book, then a booking after a read-back |
| "Can you move my appointment to Tuesday evening?" | A lookup by phone number, then a reschedule |
| "Can I come on Sunday?" | A tool refusing an action, and the receptionist recovering |
| "I have a fever. Which medicine should I take?" | A refusal to give medical advice, with an appointment offered instead |
| "I want to talk to a real person." | A handoff, which then appears on the dashboard's call-back list |

## A call, step by step

**1. The caller opens the page and starts a call.** The top of the page shows that the
receptionist is answering even though the front desk is closed, and how many lines are free.

![The call page before a call](docs/screenshots/01-call-page.png)

**2. The receptionist listens, thinks, acts and speaks.** The four steps under the orb light
up in turn. Each action appears in the conversation in plain language, and the appointment
slip fills in and is stamped the moment the booking is saved. (The picture at the top of
this page shows this state with sample data.)

**3. The clinic sees what happened.** The dashboard opens on what needs a person: who to
ring back, the appointment book, and when patients call.

![The clinic dashboard overview](docs/screenshots/03-dashboard-overview.png)

**4. Any call can be read back.** Each transcript shows what was said, every tool call with
its arguments and result, and whether the receptionist was interrupted.

![The calls list and one call's transcript](docs/screenshots/04-call-transcript.png)

**5. Engineers get the agent's numbers.** Reply delay by step, call length, and how often
each action ran and was refused by the booking rules.

![Agent performance](docs/screenshots/05-agent-performance.png)

## Use it for your own clinic

Everything specific to one clinic is in [clinic.json](clinic.json):

| Key | What it sets |
| --- | --- |
| `product` | The product name and tagline, the author, and the licence shown in the footer |
| `assistant.name` | The receptionist's name, used in the greeting, the prompt and both pages |
| `clinic` | Name, address, phone number, opening hours as spoken, and payment methods |
| `sessions` | The bookable sessions of a day, as start and end times |
| `slot_minutes` | The length of one appointment slot |
| `booking_window_days` | How far ahead a caller can book |
| `doctors` | Each doctor's id, name, specialty and fee |

Edit the file and restart the server. To keep several clinics side by side, point
`CLINIC_FILE` at a different file. The appointment book and call log are stored in
`clinic.db`, created on first start.

## How it works

```mermaid
flowchart LR
    Mic[Browser microphone] -- WebRTC --> VAD[Voice activity and<br/>turn detection]
    VAD --> STT[Speech to text:<br/>Whisper large v3 turbo on Groq]
    STT --> LLM[Gemini 3.5 Flash Lite<br/>with clinic tools]
    LLM <--> Tools[Eight tools:<br/>validate, then read or write]
    Tools <--> DB[(Appointment book<br/>and call log, SQLite)]
    LLM --> TTS[Text to speech:<br/>Piper, local]
    TTS -- WebRTC --> Spk[Browser speaker]
    LLM -. actions and timings .-> Page[Call page:<br/>transcript, slip, steps]
    DB --> Dash[Clinic dashboard]
```

1. **The browser** sends microphone audio to the server over WebRTC and plays the reply.
2. **Voice activity and turn detection** decide when the caller has finished a turn, and stop
   the receptionist when the caller interrupts.
3. **Speech to text** transcribes the turn with a hosted Whisper model.
4. **The model** reads the conversation and either replies or calls a tool. It has the
   clinic's doctors and today's date in its instructions, and nothing else about availability.
5. **A tool** validates the request against the clinic's rules, then reads or writes the
   appointment book. Its result, including a refusal, goes back to the model.
6. **Text to speech** speaks the reply sentence by sentence, on the server, with no API call.
7. **The call page** receives each action and each reply's delay over the same connection,
   and updates the transcript and the appointment slip.
8. **Every turn, action and timing** is written to the call log, which the dashboard reads.

### Components

| Component | What it does | Code |
| --- | --- | --- |
| Voice pipeline | Assembles the transport, speech recognition, model, tools and voice into one Pipecat pipeline per call, with a time limit and a spoken goodbye when it is reached | [bot.py](bot.py) |
| Instructions | The receptionist's prompt: voice style, what to collect before booking, read-back rules, and the medical and emergency rules | [bot.py](bot.py) |
| Clinic tools | Eight actions with their schemas: clinic details, doctors, free slots, book, find, cancel, reschedule and hand off. Plain functions that return a dict, so they are tested without any voice or model code | [clinic/tools.py](clinic/tools.py) |
| Appointment book | SQLite tables for doctors, appointments and the call log. A unique index makes a double booking impossible even if two calls race for a slot | [clinic/db.py](clinic/db.py) |
| Call logging | Each caller turn, reply, tool call and per-turn latency breakdown, stored against the call. Typed messages are captured by a pipeline observer | [bot.py](bot.py) |
| Dashboard figures | Outcomes, booking completion, reasons for calling, demand by hour, the call-back list, the appointment book, and masking of names and phone numbers | [clinic/stats.py](clinic/stats.py) |
| Server | One FastAPI process: WebRTC signalling, the data API, both pages, and the cap on simultaneous calls | [server.py](server.py) |
| Call page | Vanilla JavaScript on Pipecat's browser client, built with Vite: the orb, live transcript, step indicator, appointment slip and call recap | [web/](web/) |
| Dashboard page | One HTML file with no build step: overview, calls and agent performance | [dashboard.html](dashboard.html) |
| Clinic settings | Names, doctors, fees and hours for one clinic | [clinic.json](clinic.json) |

### Technology choices

| Part | Choice | Why |
| --- | --- | --- |
| Pipeline | [Pipecat](https://github.com/pipecat-ai/pipecat) 1.17 | Handles streaming audio, turn-taking and interruptions |
| Speech to text | Whisper large v3 turbo on Groq | A local model was too slow and too inaccurate on a CPU (see [Problems found and fixed](#problems-found-and-fixed)) |
| Model | Gemini 3.5 Flash Lite | Fast first token, reliable tool calling, free tier |
| Text to speech | Piper, running locally | No rate limit, and under 0.2 s to first audio |
| Storage | SQLite | The appointment book and the call log in one file, with no service to run |
| Server | FastAPI | One process for pages, API and signalling |

## Results

These are measurements from development testing, not an evaluation. All calls were made by
one speaker on one laptop (Intel i5-12450H, no GPU, Windows 11), using
`gemini-3.5-flash-lite` and Groq on their free tiers.

### Latency per step

Time to first output for each service, from one booking call:

| Step | Median | Samples |
| --- | --- | --- |
| Speech to text | 0.65 s | 10 turns |
| Model, first token | 0.79 s | 21 requests |
| Text to speech, first audio | 0.09 s | 18 sentences |

### End-to-end reply delay

From the caller going quiet to the receptionist starting to speak, as recorded by the
pipeline's latency observer: a median of **2.4 s over 3 spoken replies**. The parts:

| Part | Median |
| --- | --- |
| Model inference, including tool calls | 1.15 s |
| Transcription | 0.49 s |
| Waiting to be sure the caller has stopped | 0.20 s |
| Speech synthesis | 0.14 s |
| Turn detection | 0.05 s |

Three replies is a first reading, not a benchmark. The dashboard keeps a running median as
more calls are made.

### Call outcomes

From the 12 test calls in the call log:

| Measure | Value |
| --- | --- |
| Calls that asked for a slot and ended in a booking | 8 of 9 |
| Calls handed to staff | 1 |
| Tool calls made | 42 |
| Tool calls refused by the booking rules | 1 |
| Typical call length | 1 min 52 s |

Most turns in these calls were typed, not spoken, and several calls predate fixes described
below, so these numbers describe the test log and not how the system would do with real
patients.

## Problems found and fixed

These came from testing with a real voice. Each was diagnosed from logs or measurements
before anything was changed.

| Symptom | Cause | Fix | Result |
| --- | --- | --- | --- |
| The agent connected but never spoke | The first local voice took 6 to 10 s per sentence, and the pipeline discards audio that takes over 3 s | Switched to Piper and raised the limit | Audio plays |
| Replies arrived late and words were misheard ("timings" became "techniques") | Whisper base on a CPU took 4 to 14 s per turn | Moved speech to text to a hosted large model | 0.65 s per turn |
| Phantom caller lines such as "Doctor, physician." | A vocabulary prompt given to Whisper, which it repeats back on silence or noise | Removed the prompt | Phantom lines gone |
| The voice paused between sentences | Windows 11 ran the windowless server process at reduced speed, mostly on efficiency cores | Raise process priority and opt out of power throttling at startup | Voice first audio 1.6 s to 0.09 s |
| Dashboard transcripts were missing caller lines | Logging used an event that misses late transcripts, and typed messages bypass it | Log from the context-write event, plus an observer for typed text | Complete transcripts |
| A rescheduled call was listed as a missed booking | Moving an appointment also checks free slots, which was counted as wanting a new one | A successful reschedule no longer counts as a booking attempt | Correct call-back list and completion rate |
| Transcripts showed full phone numbers | Only the tables were masked | Mask numbers and full names inside transcripts and tool calls | Masked everywhere on the dashboard |

## Configuration

Set in `.env`; [.env.example](.env.example) lists every variable.

**Keys**

| Variable | Default | Meaning |
| --- | --- | --- |
| `GOOGLE_API_KEY` | | Gemini API key. Required |
| `GROQ_API_KEY` | | Groq API key for speech recognition. Without it, a local Whisper model is used, which is much slower on a CPU |

**Models**

| Variable | Default | Meaning |
| --- | --- | --- |
| `LLM_MODEL` | `gemini-3.5-flash-lite` | The Gemini model |
| `STT_MODEL` | `base` | The local Whisper model, used only without a Groq key |
| `TTS_VOICE` | `en_US-amy-medium` | The Piper voice |

**Server**

| Variable | Default | Meaning |
| --- | --- | --- |
| `HOST` | `localhost` | Address the server listens on |
| `PORT` | `7860` | Port for the call page, dashboard and API |
| `MAX_CALLS` | `2` | Calls allowed at once. A further caller is told the lines are busy |
| `MAX_CALL_SECONDS` | `480` | Length of a call before the receptionist says goodbye and ends it |
| `CLINIC_FILE` | `clinic.json` | The clinic settings file to load |

## HTTP API

Interactive documentation is served at `/docs`.

| Endpoint | Purpose |
| --- | --- |
| `GET /` | The call page |
| `GET /dashboard` | The clinic dashboard |
| `POST /api/offer`, `PATCH /api/offer` | WebRTC signalling. An accepted offer starts one receptionist |
| `GET /api/status` | Lines in use, the line limit, and whether the front desk is staffed now |
| `GET /api/clinic` | The clinic's public details and doctors |
| `GET /api/overview?days=…` | Dashboard figures for today, the last N days, or all time |
| `GET /api/diary?day=…` | The appointment book for one day |
| `GET /api/calls/{id}` | One call with its masked transcript |
| `POST /api/follow-ups` | Mark a caller as rung back, or put them back on the list |
| `GET /license` | The licence text |

## Project layout

```
server.py           web server: pages, data API, WebRTC signalling, call limits
bot.py              voice pipeline, the receptionist's instructions, call logging
clinic.json         settings for one clinic: names, doctors, fees, hours
clinic/
  tools.py          the eight actions and their schemas
  db.py             appointment book and call log (SQLite)
  stats.py          dashboard figures, call-back list, privacy masking
web/                the call page (index.html, src/main.js, src/style.css), built with Vite
dashboard.html      the clinic dashboard, one file with no build step
docs/               logo and screenshots
tests/              31 tests
```

## Development

```bash
python -m pytest            # 31 tests; no API key, microphone or network needed
```

The tests cover the booking rules (hours, closures, double bookings, rescheduling, bad
input) and the dashboard's figures (outcomes, call-backs, the appointment book, masking,
desk hours), each against a fresh temporary database.

The voice path is checked by hand: a scripted WebRTC client was used once to confirm that
the server answers a call and sends audio, and the rest comes from real calls. There is no
automated evaluation of the conversation yet; see [Roadmap](#roadmap).

`python bot.py -t webrtc` starts the same pipeline behind Pipecat's own test page, which is
useful for debugging the pipeline without the call page. While working on the call page,
`npm run dev` in `web/` gives live reload and forwards API calls to the running server.

## Privacy and safety

- **What is sent to providers:** the caller's audio goes to Groq for transcription, and the
  transcript, the receptionist's instructions and tool results go to Google's Gemini API.
  Speech is synthesised on the server and is not sent anywhere.
- **What is stored:** every call's transcript, tool calls and timings, and each appointment's
  patient name and phone number, in a local SQLite file, in full.
- **What the dashboard shows:** names are shortened and phone numbers reduced to their last
  four digits, in tables and inside transcripts. A name mentioned only in passing, with no
  booking, is not recognised as a name and is shown as spoken.
- **No login:** the dashboard and the API are open to anyone who can reach the server,
  including the button that marks a caller as rung back. The server listens on localhost by
  default. Do not expose it with real patient data without adding authentication.
- **What the receptionist can change:** it can create, move and cancel appointments in the
  appointment book. It cannot take payment, send messages or reach anything outside the database.
- **Medical safety:** the instructions forbid medical advice and send emergencies to the
  emergency number, then to staff. This relies on the model following its instructions. It
  was checked by hand on a few calls and has not been evaluated systematically.
- **This is a demo.** It is not a medical device and has not been used with real patients.

## Limitations

- **English only.** Recognition was tested with one Indian-English speaker.
- **Browser calls only.** There is no phone number. The pipeline framework supports
  telephony providers, but that path is not built or tested here.
- **Small numbers.** Twelve test calls by one person, most of them typed. Nothing here is a
  measured accuracy for real patients.
- **No conversation evals.** Tool logic and dashboard figures are tested; whether the
  receptionist says and does the right thing across many scripted calls is not.
- **One clinic per server.** A second clinic needs a second settings file and a second process.
- **Fixed in code:** the Sunday closure, fees in rupees, and the 112 emergency number.
- **Speech recognition depends on a hosted service** and its free-tier limits. The local
  fallback works but is too slow for a natural conversation on a CPU.
- **Phone numbers by voice** were unreliable with the first, local recogniser, and have not
  been checked systematically since the switch to the hosted model.
- **Tested on Windows 11 only.** The process-priority setting that removed the voice lag is
  Windows-specific; Linux and macOS are untested.
- **No authentication**, as described under [Privacy and safety](#privacy-and-safety).
- **The call-back list is a heuristic:** a caller who only asked about slots out of
  curiosity is listed as having left without booking.

## Roadmap

- An evaluation set of scripted calls with expected outcomes, run on every change.
- Hindi and mixed Hindi-English calls.
- A hosted public demo.
- A real phone number through a telephony provider.
- Staff login for the dashboard, and several clinics on one server.

## Author

Built by [Nikhil Bansal](https://github.com/NikhilBansal28).

## License

[MIT](LICENSE)
