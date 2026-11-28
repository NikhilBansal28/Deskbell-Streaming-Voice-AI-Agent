"""The whole site in one process. Run `python server.py` and open http://localhost:7860.

/            the call page (built from web/ into web/dist)
/dashboard   the call dashboard
/api/offer   WebRTC signalling: each accepted offer starts one receptionist
/api/...     data for the two pages
"""

import html
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from loguru import logger
from pydantic import BaseModel
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.connection import IceServer, SmallWebRTCConnection
from pipecat.transports.smallwebrtc.request_handler import (
    SmallWebRTCPatchRequest,
    SmallWebRTCRequest,
    SmallWebRTCRequestHandler,
)
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport

import bot
from clinic import db, stats

ROOT = Path(__file__).parent
SITE = ROOT / "web" / "dist"
HOST = os.getenv("HOST", "localhost")
PORT = int(os.getenv("PORT", "7860"))
# Each call runs speech models and uses API quota, so a public demo caps how many run at once.
MAX_CALLS = int(os.getenv("MAX_CALLS", "2"))

handler = SmallWebRTCRequestHandler(ice_servers=[IceServer(urls="stun:stun.l.google.com:19302")])
active_calls: set[str] = set()


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    yield
    await handler.close()


app = FastAPI(title=db.PRODUCT["name"], lifespan=lifespan)


async def run_call(connection: SmallWebRTCConnection) -> None:
    transport = SmallWebRTCTransport(
        webrtc_connection=connection,
        params=TransportParams(audio_in_enabled=True, audio_out_enabled=True),
    )
    await bot.run_bot(transport)


@app.post("/api/offer")
async def offer(request: SmallWebRTCRequest, background_tasks: BackgroundTasks):
    # A renegotiation of a call already in progress carries that call's connection id.
    if request.pc_id not in active_calls and len(active_calls) >= MAX_CALLS:
        raise HTTPException(status_code=503, detail="All lines are busy. Try again in a minute.")

    async def start_call(connection: SmallWebRTCConnection):
        async def tracked():
            active_calls.add(connection.pc_id)
            try:
                await run_call(connection)
            finally:
                active_calls.discard(connection.pc_id)

        background_tasks.add_task(tracked)

    return await handler.handle_web_request(request=request, webrtc_connection_callback=start_call)


@app.patch("/api/offer")
async def ice_candidate(request: SmallWebRTCPatchRequest):
    await handler.handle_patch_request(request)
    return {"status": "success"}


@app.get("/api/clinic")
def clinic():
    return {**db.CLINIC, "assistant": db.ASSISTANT, "product": db.PRODUCT["name"], "doctors": db.list_doctors()}


@app.get("/api/status")
def status():
    return {"active_calls": len(active_calls), "max_calls": MAX_CALLS, "desk": stats.desk_status()}


@app.get("/api/overview")
def overview(days: int | None = None):
    return stats.overview(days)


@app.get("/api/diary")
def diary(day: str | None = None):
    return stats.diary(day)


class Handled(BaseModel):
    key: str
    handled: bool


@app.post("/api/follow-ups")
def mark_follow_up(body: Handled):
    stats.set_handled(body.key, body.handled)
    return {"ok": True}


@app.get("/api/calls/{call_id}")
def call(call_id: str):
    detail = stats.call_detail(call_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="No call has that id.")
    return detail


# The pages name the product, clinic and receptionist with {{placeholders}}, filled in here
# from clinic.json so the same pages serve any clinic.
NAMES = {
    "product": db.PRODUCT["name"],
    "tagline": db.PRODUCT["tagline"],
    "clinic": db.CLINIC["name"],
    "assistant": db.ASSISTANT,
    "author": db.PRODUCT["author"],
    "author_url": db.PRODUCT["author_url"],
    "license": db.PRODUCT["license"],
    "year": db.PRODUCT["copyright_year"],
}


def render(path: Path) -> HTMLResponse:
    page = path.read_text(encoding="utf-8")
    for key, value in NAMES.items():
        page = page.replace("{{" + key + "}}", html.escape(value))
    return HTMLResponse(page, headers={"Cache-Control": "no-store"})


@app.get("/license")
def license_text():
    return PlainTextResponse((ROOT / "LICENSE").read_text(encoding="utf-8"))


@app.get("/dashboard")
def dashboard():
    return render(ROOT / "dashboard.html")


@app.get("/")
def call_page():
    if not (SITE / "index.html").exists():
        raise HTTPException(status_code=503, detail="The call page has not been built yet.")
    return render(SITE / "index.html")


if SITE.exists():
    # Mounted last so the routes above win. html=True serves index.html at "/".
    app.mount("/", StaticFiles(directory=SITE, html=True), name="site")
else:
    logger.warning("web/dist is missing. Build the call page with: cd web && npm install && npm run build")


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    bot.run_at_full_speed()
    logger.info(f"Call page: http://{HOST}:{PORT}   Dashboard: http://{HOST}:{PORT}/dashboard")
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")
