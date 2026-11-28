import { PipecatClient } from "@pipecat-ai/client-js";
import { SmallWebRTCTransport } from "@pipecat-ai/small-webrtc-transport";

const $ = (id) => document.getElementById(id);
// Names come from clinic.json, written onto the page by the server.
const named = (key, fallback) => { const v = document.documentElement.dataset[key]; return v && !v.startsWith("{{") ? v : fallback; };
const ASHA = named("assistant", "Asha"), CLINIC = named("clinic", "the clinic");
const el = (tag, cls, text) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text != null) node.textContent = text;
  return node;
};

const ui = {
  orb: $("orb"), orbLabel: $("orb-label"), status: $("line-status"), statusText: $("line-status-text"),
  title: $("call-title"), lede: $("lede"), start: $("start"), startLabel: $("start-label"),
  mute: $("mute"), end: $("end"), notice: $("notice"), feed: $("feed"), starters: $("starters"),
  type: $("type"), typeInput: $("type-input"), convoSub: $("convo-sub"), audio: $("bot-audio"),
  slip: $("slip"), slipTitle: $("slip-title"), stamp: $("stamp"), slipFoot: $("slip-foot"),
  steps: [...$("steps").children], recap: $("recap"), hint: $("hint"),
};

let client = null;
let phase = "idle"; // idle | connecting | live | ended
let botSpeaking = false;
let thinking = false;
let busyWith = null; // what the agent is doing right now, if it is using a tool
let callId = null;
let startedAt = 0;
let timer = null;
let doctors = {};

/* ---------- Clinic details ---------- */

const money = (rupees) => "₹" + rupees;
const clock = (secs) => Math.floor(secs / 60) + ":" + String(Math.floor(secs % 60)).padStart(2, "0");
const day = (iso) => {
  const date = new Date(iso + "T00:00:00");
  return isNaN(date) ? iso : date.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" });
};

async function loadClinic() {
  try {
    const clinic = await (await fetch("/api/clinic")).json();
    $("clinic-hours").textContent = clinic.hours;
    doctors = Object.fromEntries(clinic.doctors.map((d) => [d.id, d]));
    $("doctors").replaceChildren(...clinic.doctors.map((d) => {
      const row = el("li");
      row.append(el("span", "name", d.name), el("span", "spec", d.specialty), el("span", "fee", money(d.fee)));
      return row;
    }));
  } catch {
    // The page still works without this panel; the agent has the same details.
  }
}

/* ---------- Orb and status ---------- */

function render() {
  let state = phase;
  let label = "Ready when you are";
  if (phase === "connecting") label = "Connecting you to the front desk…";
  if (phase === "ended") label = "Call ended";
  if (phase === "live") {
    if (botSpeaking) { state = "speaking"; label = `${ASHA} is speaking`; }
    else if (busyWith) { state = "thinking"; label = busyWith; }
    else if (thinking) { state = "thinking"; label = `${ASHA} is thinking…`; }
    else { state = "listening"; label = "Listening. Go ahead."; }
  }
  ui.orb.dataset.state = state;
  ui.orbLabel.textContent = label;
  // Light the step of the turn that is happening: hears, thinks, acts, speaks.
  const step = phase !== "live" ? -1 : botSpeaking ? 3 : busyWith ? 2 : thinking ? 1 : 0;
  ui.steps.forEach((item, index) => { item.dataset.on = String(index === step); });
}

const meters = {};
let audioContext = null;

function meter(kind, track) {
  try {
    audioContext ??= new AudioContext();
    const analyser = audioContext.createAnalyser();
    analyser.fftSize = 512;
    audioContext.createMediaStreamSource(new MediaStream([track])).connect(analyser);
    meters[kind] = { analyser, samples: new Uint8Array(analyser.fftSize) };
  } catch {
    // No level meter just means the orb doesn't move with the sound.
  }
}

function loudness(kind) {
  const m = meters[kind];
  if (!m) return 0;
  m.analyser.getByteTimeDomainData(m.samples);
  let sum = 0;
  for (const sample of m.samples) sum += ((sample - 128) / 128) ** 2;
  return Math.min(1, Math.sqrt(sum / m.samples.length) * 4.5);
}

let shown = 0;
function animate() {
  const target = phase !== "live" ? 0 : botSpeaking ? loudness("bot") : loudness("mic");
  shown += (target - shown) * 0.35;
  ui.orb.style.setProperty("--level", shown.toFixed(3));
  requestAnimationFrame(animate);
}

/* ---------- Conversation feed ---------- */

let botBubble = null; // the receptionist's reply being built, one entry per spoken segment
let callerBubble = null;

function push(node) {
  ui.feed.append(node);
  node.scrollIntoView({ block: "nearest", behavior: "smooth" });
}

function bubble(role, name) {
  const node = el("li", "msg " + role);
  const text = el("div", "text");
  node.append(el("div", "who", name), text);
  push(node);
  return { node, text };
}

function callerSaid(data) {
  if (!data.text?.trim() || data.input_type === "backchannel") return;
  botBubble = null;
  if (!callerBubble) callerBubble = bubble("caller", data.input_type === "chat" ? "You (typed)" : "You");
  callerBubble.text.textContent = data.text;
  callerBubble.node.classList.toggle("live", data.final === false);
  if (data.final !== false) callerBubble = null;
}

function botSaid(data) {
  if (!data.text && !data.spoken_progress) return;
  callerBubble = null;
  if (!botBubble) botBubble = { ...bubble("receptionist", `${ASHA}`), segments: new Map() };
  // Each segment (a sentence) arrives once in full, then again as it is spoken.
  const progress = data.spoken_progress;
  const full = progress ? (progress.accumulated_text || "") + (progress.remaining_text || "") : data.text;
  const key = data.segment_id ?? "loose-" + botBubble.segments.size;
  if (full.trim()) botBubble.segments.set(key, full.trim());
  botBubble.text.textContent = [...botBubble.segments.values()].join(" ");
}

const phoneTail = (phone) => "number ending " + String(phone ?? "").slice(-4);
const doctorName = (id) => doctors[id]?.name ?? "the doctor";

/** Plain-language line for an action the agent took, plus what it was doing while it ran. */
function describe(name, args, result) {
  const failed = result && result.ok === false;
  switch (name) {
    case "get_clinic_info": return "Looked up the clinic's details";
    case "list_doctors": return "Looked up the doctors";
    case "find_slots": {
      if (failed) return `Couldn't check ${day(args.date)}: ${result.error}`;
      const free = (result.morning?.length ?? 0) + (result.evening?.length ?? 0);
      return `Checked ${doctorName(args.doctor_id)}'s diary for ${day(args.date)}: ${free} free`;
    }
    case "book_appointment":
      return failed ? `Couldn't book: ${result.error}` : `Saved the booking, reference #${result.appointment_id}`;
    case "find_appointments":
      return `Found ${result.appointments?.length ?? 0} booking(s) for the ${phoneTail(args.phone)}`;
    case "cancel_appointment": return failed ? `Couldn't cancel: ${result.error}` : "Cancelled the appointment";
    case "reschedule_appointment":
      return failed ? `Couldn't move it: ${result.error}` : `Moved the appointment to ${day(result.date)}, ${result.time}`;
    case "transfer_to_human": return "Passed the call to clinic staff";
    default: return name;
  }
}

function showAction({ name, arguments: args, result }) {
  botBubble = null;
  const ok = result?.ok !== false;
  const node = el("li");
  const details = el("details", "action");
  details.dataset.ok = String(ok);
  const summary = el("summary");
  summary.append(el("span", "tick", ok ? "✓" : "!"), el("span", "what", describe(name, args ?? {}, result ?? {})), el("span", "more", "details"));
  details.append(summary, el("pre", null, `${name}(${JSON.stringify(args ?? {}, null, 1)})\n→ ${JSON.stringify(result ?? {}, null, 1)}`));
  node.append(details);
  push(node);
  updateSlip(name, args ?? {}, result ?? {});
}

/* ---------- Appointment slip ---------- */

function setField(id, value) {
  const node = $(id);
  const text = value == null || value === "" ? "–" : String(value);
  if (node.textContent === text) return;
  node.textContent = text;
  node.classList.toggle("blank", text === "–");
  node.classList.remove("filled");
  if (text !== "–") requestAnimationFrame(() => node.classList.add("filled"));
}

function slipStatus(status, title, stamp, foot) {
  ui.slip.dataset.status = status;
  ui.slipTitle.textContent = title;
  ui.stamp.hidden = !stamp;
  ui.stamp.textContent = stamp ?? "";
  ui.slipFoot.textContent = foot;
}

function updateSlip(name, args, result) {
  const ok = result.ok !== false;
  if (name === "find_slots" && ok && ui.slip.dataset.status !== "booked") {
    const doctor = doctors[args.doctor_id];
    setField("slip-doctor", doctor?.name);
    setField("slip-date", day(args.date));
    setField("slip-fee", doctor ? money(doctor.fee) : null);
    slipStatus("pending", "Choosing a time", "In progress", `${ASHA} has the diary open. Pick a time, then give your name and number.`);
  }
  if (name === "book_appointment" && ok) {
    setField("slip-doctor", result.doctor);
    setField("slip-date", day(result.date));
    setField("slip-time", result.time);
    setField("slip-patient", args.patient_name);
    setField("slip-phone", args.phone);
    setField("slip-fee", money(result.fee));
    slipStatus("booked", "You're booked in", "Booked #" + result.appointment_id, "Saved to the clinic's diary. Pay the fee at the desk when you arrive.");
  }
  if (name === "find_appointments" && ok && result.appointments?.length) {
    const found = result.appointments[0];
    setField("slip-doctor", found.doctor);
    setField("slip-date", day(found.day));
    setField("slip-time", found.time);
    setField("slip-patient", found.patient_name);
    setField("slip-phone", args.phone);
    setField("slip-fee", doctors[found.doctor_id] ? money(doctors[found.doctor_id].fee) : null);
    slipStatus("booked", "Your booking", "Booked #" + found.id, `This is the booking ${ASHA} found for that phone number.`);
  }
  if (name === "reschedule_appointment" && ok) {
    setField("slip-date", day(result.date));
    setField("slip-time", result.time);
    slipStatus("booked", "Booking moved", "Rescheduled", "The old time is free again for someone else.");
  }
  if (name === "cancel_appointment" && ok) {
    slipStatus("cancelled", "Booking cancelled", "Cancelled", "The slot is free again for someone else.");
  }
}

function resetSlip() {
  for (const id of ["slip-doctor", "slip-date", "slip-time", "slip-patient", "slip-phone", "slip-fee"]) setField(id, null);
  slipStatus("empty", "Nothing booked yet", null, `${ASHA} fills this in as you talk. It updates the moment the booking is saved.`);
}

/* ---------- Call lifecycle ---------- */

function notice(message) {
  ui.notice.hidden = !message;
  ui.notice.textContent = message ?? "";
}

function explain(error) {
  const text = String(error?.message ?? error ?? "");
  if (/NotAllowed|Permission|denied/i.test(text)) return "The microphone is blocked. Allow it in your browser's address bar, then start the call again.";
  if (/NotFound|no.*device/i.test(text)) return "No microphone was found. Plug one in, then start the call again.";
  if (/503|busy/i.test(text)) return "All lines are busy right now. Try again in a minute.";
  return "The call couldn't connect. Check your connection and try again.";
}

function setPhase(next) {
  phase = next;
  const live = next === "live";
  ui.start.hidden = live;
  ui.start.disabled = next === "connecting";
  ui.startLabel.textContent = next === "connecting" ? "Connecting…" : next === "ended" ? "Call again" : "Start call";
  ui.mute.hidden = ui.end.hidden = ui.type.hidden = !live;
  ui.starters.dataset.live = String(live);
  ui.status.dataset.live = live ? "true" : next === "ended" ? "ended" : "false";
  ui.hint.hidden = live;
  if (next === "idle") ui.statusText.textContent = `${ASHA} is answering now`;
  if (next === "connecting") ui.statusText.textContent = "Dialling…";
  render();
}

async function startCall() {
  notice(null);
  ui.feed.replaceChildren();
  resetSlip();
  botBubble = callerBubble = callId = busyWith = null;
  botSpeaking = thinking = false;
  ui.recap.hidden = true;
  ui.title.textContent = "Call the front desk.";
  ui.convoSub.textContent = `Every line and every action ${ASHA} takes shows up here.`;
  setPhase("connecting");

  client = new PipecatClient({
    transport: new SmallWebRTCTransport(),
    enableMic: true,
    enableCam: false,
    callbacks: {
      onBotReady: () => {
        startedAt = Date.now();
        setPhase("live");
        timer = setInterval(() => { ui.statusText.textContent = "On a call · " + clock((Date.now() - startedAt) / 1000); }, 500);
      },
      onTrackStarted: (track, participant) => {
        if (track.kind !== "audio") return;
        if (participant?.local) return meter("mic", track);
        ui.audio.srcObject = new MediaStream([track]);
        meter("bot", track);
      },
      onUserStartedSpeaking: () => { thinking = false; render(); },
      onUserStoppedSpeaking: () => { thinking = true; render(); },
      onBotStartedSpeaking: () => { botSpeaking = true; thinking = false; busyWith = null; render(); },
      onBotStoppedSpeaking: () => { botSpeaking = false; render(); },
      onUserInput: callerSaid,
      onBotOutput: botSaid,
      onLLMFunctionCallInProgress: (data) => {
        busyWith = /slot|appointment/.test(data.function_name ?? "") ? "Checking the diary…" : "Looking that up…";
        render();
      },
      onServerMessage: (message) => {
        if (message?.type === "call") callId = message.id;
        if (message?.type === "tool") { busyWith = null; showAction(message); render(); }
        if (message?.type === "latency") push(el("li", "meta", `replied in ${message.total_secs.toFixed(1)} s`));
      },
      onDisconnected: endCall,
      onError: (message) => notice(explain(message?.data?.message ?? message)),
    },
  });

  try {
    await client.connect({ webrtcRequestParams: { endpoint: "/api/offer" } });
  } catch (error) {
    notice(explain(error));
    client = null;
    setPhase("idle");
  }
}

function endCall() {
  if (phase !== "live" && phase !== "connecting") return;
  clearInterval(timer);
  const length = startedAt ? clock((Date.now() - startedAt) / 1000) : null;
  setPhase("ended");
  ui.statusText.textContent = length ? "Call ended · " + length : "Call ended";
  ui.title.textContent = "Thanks for calling.";
  // One line on what the call achieved, read off the slip.
  const field = (id) => $(id).textContent;
  const outcome = { booked: `${ui.slipTitle.textContent}: ${field("slip-doctor")}, ${field("slip-date")} at ${field("slip-time")}.`,
                    cancelled: "The booking was cancelled.", pending: "No booking was saved on this call." }[ui.slip.dataset.status];
  ui.recap.textContent = outcome ?? "No booking was made on this call.";
  ui.recap.hidden = false;
  if (callId) {
    const link = el("a", null, "See this call on the dashboard");
    link.href = "/dashboard#" + callId;
    ui.convoSub.replaceChildren("The call is saved with its timings. ", link, ".");
  }
  ui.mute.setAttribute("aria-pressed", "false");
  ui.mute.textContent = "Mute";
  const finished = client;
  client = null;
  finished?.disconnect().catch(() => {});
}

/* ---------- Live status and figures ---------- */

async function loadStatus() {
  try {
    const live = await (await fetch("/api/status")).json();
    const free = live.max_calls - live.active_calls;
    $("lines-dot").className = "dot " + (free ? "live" : "busy");
    $("lines-status").textContent = free
      ? `${ASHA} is taking calls, ${free} ${free === 1 ? "line" : "lines"} free`
      : "All lines are busy right now";
    $("desk-dot").className = "dot " + (live.desk.open ? "good" : "");
    $("desk-status").textContent = live.desk.label;
  } catch {
    $("lines-status").textContent = "Can't reach the front desk";
    $("lines-dot").className = "dot";
  }
}

async function loadProof() {
  try {
    const all = await (await fetch("/api/overview")).json();
    if (!all.calls) return;
    $("proof-calls").textContent = all.calls;
    $("proof-rate").textContent = all.booking_calls ? Math.round(100 * all.booked_calls / all.booking_calls) + "%" : "–";
    $("proof-delay").textContent = all.median_delay_secs == null ? "–" : all.median_delay_secs.toFixed(1) + " s";
    $("proof").hidden = false;
  } catch {
    // The figures are a nice-to-have; the call works without them.
  }
}

ui.start.addEventListener("click", startCall);
ui.end.addEventListener("click", endCall);
ui.mute.addEventListener("click", () => {
  const muted = ui.mute.getAttribute("aria-pressed") !== "true";
  client?.enableMic(!muted);
  ui.mute.setAttribute("aria-pressed", String(muted));
  ui.mute.textContent = muted ? "Unmute" : "Mute";
});

function sendTyped(text) {
  if (phase !== "live" || !text.trim()) return;
  client.sendText(text.trim()).catch(() => notice("That message didn't send. Try again."));
}
ui.type.addEventListener("submit", (event) => {
  event.preventDefault();
  sendTyped(ui.typeInput.value);
  ui.typeInput.value = "";
});
ui.starters.addEventListener("click", (event) => {
  const starter = event.target.closest(".starter");
  if (starter) sendTyped(starter.textContent);
});

/* ---------- Preview (development only) ----------
   /?preview=live or /?preview=booked draws a mid-call state without a call,
   for checking the layout and taking screenshots. */
function preview(kind) {
  setPhase("live");
  ui.statusText.textContent = "On a call · 1:12";
  botSaid({ text: `Hello, thank you for calling ${CLINIC}. This is ${ASHA}. How can I help you today?`, segment_id: 1 });
  callerSaid({ text: "I'd like to see the skin doctor on Monday.", input_type: "transcription", final: true });
  showAction({ name: "find_slots", arguments: { doctor_id: 2, date: "2026-11-30" }, result: { ok: true, date: "2026-11-30", morning: ["10:00 AM", "10:30 AM", "11:00 AM"], evening: ["5:00 PM", "5:30 PM"] } });
  botSaid({ text: "Dr. Mehta has openings on Monday the 30th at 10 AM, 10:30 AM, or 11 AM. Which works for you?", segment_id: 2 });
  push(el("li", "meta", "replied in 1.6 s"));
  if (kind === "booked") {
    callerSaid({ text: "10:30 please. It's for Rahul Sharma, 98765 43210.", input_type: "transcription", final: true });
    showAction({ name: "book_appointment", arguments: { doctor_id: 2, date: "2026-11-30", time: "10:30", patient_name: "Rahul Sharma", phone: "9876543210" }, result: { ok: true, appointment_id: 14, doctor: "Dr. Vikram Mehta", date: "2026-11-30", time: "10:30 AM", fee: 800 } });
    botSaid({ text: "You're booked with Dr. Mehta on Monday the 30th at 10:30 AM. The fee is 800 rupees.", segment_id: 3 });
    botSpeaking = true;
    ui.orb.style.setProperty("--level", "0.55");
  }
  render();
}

setPhase("idle");
loadStatus();
loadProof();
setInterval(loadStatus, 15000);
loadClinic().then(() => {
  const wanted = new URLSearchParams(location.search).get("preview");
  if (wanted) preview(wanted);
  else requestAnimationFrame(animate);
});
