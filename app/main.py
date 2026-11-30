"""RideSaathi API + static frontend.

Endpoints
---------
GET  /              — voice-first web app
POST /api/ask       — multipart audio upload → transcript + reply (text & TTS-ready)
POST /api/ask-text  — typed query (same pipeline, no mic) — handy for testing
POST /api/confirm   — one-tap booking of the suggested ride
GET  /api/fleet     — live (simulated) fleet feed for the UI board
GET  /api/health    — service + model readiness
"""

from __future__ import annotations

import datetime
import logging
import os
import uuid
from pathlib import Path

import anyio
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .asr import Transcriber
from .fleet import TaxiFleet
from .graph import compose_response, make_graph
from .qa import QAAnswerer

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
logger = logging.getLogger("ridesaathi")

ASR = Transcriber()
QA = QAAnswerer()
FLEET = TaxiFleet()
GRAPH = make_graph(FLEET, ASR, QA)

STATIC_DIR = Path(__file__).resolve().parent / "static"

# Voice recordings + their transcripts are saved here (served at /recordings).
SAVE_DIR = Path(
    os.environ.get(
        "RS_RECORDINGS_DIR",
        str(Path(__file__).resolve().parent.parent / "recordings_transcription"),
    )
)
SAVE_DIR.mkdir(parents=True, exist_ok=True)

ALLOWED_AUDIO_EXTS = {".webm", ".ogg", ".wav", ".mp3", ".m4a", ".opus"}


def save_interaction(state: dict, audio: bytes | None = None, audio_ext: str = ".webm") -> dict:
    """Persist the exchange: the raw voice recording (if any) plus a
    transcript file with the question, answer and booking details."""
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    token = uuid.uuid4().hex[:6]
    saved: dict = {}

    if audio is not None:
        ext = audio_ext if audio_ext in ALLOWED_AUDIO_EXTS else ".webm"
        audio_name = f"{ts}_{token}{ext}"
        (SAVE_DIR / audio_name).write_bytes(audio)
        saved["audio"] = audio_name

    booking = state.get("booking")
    lines = [
        f"RideSaathi conversation — {datetime.datetime.now().isoformat(timespec='seconds')}",
        f"Audio recording: {saved.get('audio', '(typed message)')}",
        f"Transcript: {state.get('transcript', '')}",
        f"Intent: {state.get('intent') or '-'}   Destination: {state.get('destination') or '-'}",
        f"Booking: {booking['booking_id'] if booking else '-'}",
        "",
        "Answer:",
        state.get("response", ""),
        "",
    ]
    text_name = f"{ts}_{token}_transcript.txt"
    (SAVE_DIR / text_name).write_text("\n".join(lines), encoding="utf-8")
    saved["text"] = text_name
    logger.info("Saved interaction -> %s", saved)
    return saved


class AskText(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class ConfirmRequest(BaseModel):
    taxi_id: str
    lang: str | None = None


app = FastAPI(
    title="RideSaathi",
    description="Voice-first, multilingual mobility companion for India.",
    version="0.1.0",
)


@app.get("/api/health")
def health() -> dict:
    return {
        "status": "ok",
        "asr_ready": ASR.ready,
        "qa_ready": QA.ready,
        "city": FLEET.city,
        "vehicles_available": len(FLEET.available()),
    }


@app.post("/api/ask")
async def ask(file: UploadFile = File(...)) -> JSONResponse:
    audio = await file.read()
    if not audio:
        raise HTTPException(status_code=400, detail="No audio received")
    if len(audio) > 15 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Audio is too large (max 15 MB)")
    try:
        state = await anyio.to_thread.run_sync(lambda: GRAPH.invoke({"audio": audio}))
    except Exception as exc:
        logger.exception("Pipeline failed")
        return JSONResponse(
            status_code=500,
            content={
                "transcript": "",
                "response": (
                    "Sorry, something went wrong while understanding you. Please try again."
                ),
                "tts_lang": "en-IN",
            },
            headers={"x-rs-error": str(exc)[:200]},
        )
    result = _result(state)
    # Save the recording + transcript (recorded audio is kept for the record)
    try:
        result["recording"] = save_interaction(
            state,
            audio=audio,
            audio_ext=Path(file.filename or "").suffix.lower() or ".webm",
        )
    except OSError:
        logger.exception("Could not save recording")
    return JSONResponse(result)


@app.post("/api/ask-text")
async def ask_text(body: AskText) -> JSONResponse:
    state = await anyio.to_thread.run_sync(lambda: GRAPH.invoke({"text": body.text}))
    result = _result(state)
    try:
        result["recording"] = save_interaction(state)
    except OSError:
        logger.exception("Could not save transcript")
    return JSONResponse(result)


@app.post("/api/confirm")
async def confirm(body: ConfirmRequest) -> JSONResponse:
    taxi = FLEET.by_id(body.taxi_id)
    if taxi is None:
        raise HTTPException(status_code=404, detail="Vehicle not found — it may have left the area.")
    try:
        booking = FLEET.book(taxi["id"])
    except ValueError:
        # It was taken in the meantime — fall back to the next best vehicle.
        replacement = FLEET.best("balanced")
        if replacement is None:
            raise HTTPException(status_code=409, detail="No vehicles available right now.")
        booking = FLEET.book(replacement["id"])
        taxi = replacement

    pseudo_state = {
        "lang": body.lang or "en",
        "intent": "booked",
        "booking": booking,
        "candidate": booking["taxi"],
        "destination": None,
        "error": None,
    }
    result = {
        "response": compose_response(FLEET, pseudo_state["lang"], pseudo_state),
        "tts_lang": "hi-IN" if pseudo_state["lang"] == "hi" else "en-IN",
        "booking": booking,
        "confirm": None,
    }
    return JSONResponse(result)


@app.get("/api/fleet")
def fleet() -> dict:
    return {
        "city": FLEET.city,
        "currency": FLEET.currency,
        "updated_at": "live",
        "taxis": FLEET.snapshot(),
    }


def _result(state: dict) -> dict:
    lang = state.get("lang", "en")
    return {
        "transcript": state.get("transcript", ""),
        "response": state.get("response", ""),
        "tts_lang": "hi-IN" if lang == "hi" else "en-IN",
        "intent": state.get("intent"),
        "destination": state.get("destination"),
        "candidate": state.get("candidate"),
        "booking": state.get("booking"),
        "confirm": state.get("confirm"),
        "taxis": state.get("taxis", []),
        "error": state.get("error"),
    }


# Saved voice recordings + transcripts
app.mount("/recordings", StaticFiles(directory=str(SAVE_DIR)), name="recordings")

# Static frontend — mounted last so the /api/* routes win.
app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")
