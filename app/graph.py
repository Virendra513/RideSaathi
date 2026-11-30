"""RideSaathi's LangGraph pipeline.

    START ─> transcribe ─> understand ─┬─(book intent)──> book ─┐
                                       └───────────────────────> respond ─> END

- transcribe : Parakeet TDT voice → text (or typed text straight through)
- understand : XLM-RoBERTa QA extracts the concrete vehicle from a snapshot of
               the live fleet; multilingual keyword heuristics add intent,
               fare criterion and destination
- book       : reserves the chosen vehicle on the (simulated) provider feed
- respond    : composes the reply the user hears and reads, in their language
"""

from __future__ import annotations

import difflib
import logging
import re
import unicodedata
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from .fleet import TaxiFleet

logger = logging.getLogger("ridesaathi.graph")

# --------------------------------------------------------------------- state


class RidesaathiState(TypedDict, total=False):
    audio: bytes            # raw bytes uploaded from the browser
    text: str               # typed question (skip ASR)
    transcript: str
    lang: str               # "hi" | "en" — for TTS
    intent: str             # book | compare | greet
    criterion: str          # cheap | fast | balanced
    vtype: str | None       # requested vehicle type: auto | cab | bike
    destination: str | None
    qa_answer: str
    qa_confidence: float
    candidate: dict         # chosen taxi
    qa_general: bool        # QA answer is a confident non-vehicle span (general fact)
    booking: dict | None
    response: str
    confirm: dict | None    # taxi the user can still confirm with one tap
    taxis: list             # live fleet snapshot for the UI board
    error: str | None


# ------------------------------------------------------- multilingual words

def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    return re.sub(r"\s+", " ", text).strip().lower()


BOOK_WORDS = [
    "book", "booking", "booked", "reserve", "reservation", "confirm",
    "book kar", "book karo", "bookiye", "bookiya", "pukka", "paka",
    "बुक", "बुकिंग", "पक्का", "पुक्का", "रज़रव", "रज़र्व", "बुकिंग",
    "புக்", "லாக்", "ലോക്", "బుక్", "ಬುಕ್", "लोक",
]

CHEAP_WORDS = [
    "cheap", "cheapest", "affordable", "budget", "low fare", "minimum fare",
    "sasta", "sasti", "kam budget", "kam fare",
    "सस्ता", "सस्ती", "किफायती", "कम बजट",
    "மலிவு", "சாஸ்டா", "സാസ്റ്റ", "సస్ట", "ಸಾಸ್ಟಾ",
]

FAST_WORDS = [
    "fast", "fastest", "quick", "soon", "earliest", "minimum walking",
    "jaldi", "jaldi se", "as jald", "kam samay", "kam time",
    "जल्दी", "जल्दी से", "कम समय",
    "விரைவு", "तेज़", "जल्दी",
]

GREET_WORDS = [
    "hi", "hello", "hey", "namaste", "namaskar", "namaskaram", "vanakkam",
    "salaam", "salām", "kya haal",
    "नमस्ते", "नमस्कार", "सेलाम",
    "வணக்கம்", "சலாம்",
]

AUTO_WORDS = ["auto", "oto", "ऑटो", "ओटो"]
CAB_WORDS = ["cab", "cabs", "car", "कार", "कैब"]
BIKE_WORDS = ["bike", "bicycle", "scooter", "बाइक", "बाइक"]

TAKE_WORDS = [
    "take", "take me", "go to",
    "chalo", "chalu", "chala", "le chalo", "le chala", "le jao", "jao", "jaana", "jaana",
    "pannu", "panna", "pannunga",
    "चलो", "जाओ", "जाना", "ले चलो",
    "பாள்", "பால்",
]



def _fuzzy_token_hit(text: str, word: str) -> bool:
    """Fuzzy compare a word against the tokens of the text.

    ASR often mangles spoken words phonetically ("tubukkar" for "book kar",
    "Spatali" for "aspataal"), so exact matching alone is not enough."""
    w = word.lower()
    for tok in re.findall(r"[^\W_]+", text):
        t = tok.lower()
        if len(t) < 4 or len(w) < 4:
            continue
        if abs(len(t) - len(w)) > max(2, len(w) // 2):
            continue
        if difflib.SequenceMatcher(None, t, w).ratio() >= 0.78:
            return True
    return False


def _has(text: str, words: list[str]) -> bool:
    for w in words:
        for part in w.split():
            p = part.strip()
            if not p:
                continue
            if p.isascii():
                # short words: word boundary only ("hi" must not hit "which");
                # longer words: substring or fuzzy ("sastawatu" ~ "sasta",
                # "Spatali" ~ "aspataal")
                if re.search(rf"\b{re.escape(p)}\b", text):
                    return True
                if len(p) >= 4 and (p in text or _fuzzy_token_hit(text, p)):
                    return True
            elif p in text or (len(p) >= 4 and _fuzzy_token_hit(text, p)):
                # non-ASCII scripts: Devanagari vowels are combining marks, so \b
                # won't work at the end of such words — substring/fuzzy is safe here
                return True
    return False


def detect_intent(text: str, has_destination: bool = False) -> str:
    if _has(text, BOOK_WORDS):
        return "book"
    # "take me to X" / "मुझे X ले चलो" is a request, not a comparison
    if has_destination and _has(text, TAKE_WORDS):
        return "book"
    # A greeting only if it's short and carries no ride-related words
    # ("hi, take me to the market" is a request, not a greeting).
    if _has(text, GREET_WORDS) and len(text) < 40 and len(text.split()) <= 3 \
            and not _has(text, CHEAP_WORDS + FAST_WORDS):
        return "greet"
    return "compare"


def detect_criterion(text: str) -> str:
    if _has(text, CHEAP_WORDS):
        return "cheap"
    if _has(text, FAST_WORDS):
        return "fast"
    if "affordable" in text and ("walk" in text or "jaldi" in text or "fast" in text):
        return "balanced"
    return "balanced"


def detect_vehicle(text: str) -> str | None:
    if _has(text, AUTO_WORDS):
        return "auto"
    if _has(text, CAB_WORDS):
        return "cab"
    if _has(text, BIKE_WORDS):
        return "bike"
    return None


def detect_lang(transcript: str) -> str:
    if any("ऀ" <= ch <= "ॿ" for ch in transcript):  # Devanagari
        return "hi"
    return "en"


# -------------------------------------------------------------- node bodies


def make_graph(fleet: TaxiFleet, transcriber, answerer):
    """Build and compile the graph. `transcriber` and `answerer` are the
    ASR / QA wrappers (kept injectable so tests can stub them out)."""

    def transcribe_node(state: RidesaathiState) -> dict:
        if state.get("text"):
            transcript = state["text"].strip()
        else:
            try:
                transcript = transcriber.transcribe(state.get("audio") or b"")
            except Exception as exc:  # ffmpeg/model problems
                logger.exception("ASR failed")
                return {"error": "asr_failed", "response": ""}
        return {"transcript": transcript, "lang": detect_lang(transcript)}

    def understand_node(state: RidesaathiState) -> dict:
        transcript = (state.get("transcript") or "").strip()
        taxis = fleet.snapshot()
        out: dict = {"taxis": [t for t in taxis if t["status"] == "available"]}
        if not transcript:
            out["error"] = state.get("error") or "no_speech"
            return out

        text = _norm(transcript)
        destination = fleet.detect_destination(transcript)
        intent = detect_intent(text, destination is not None)
        criterion = detect_criterion(text)
        vtype = detect_vehicle(text)
        out["intent"], out["criterion"], out["vtype"], out["destination"] = (
            intent, criterion, vtype, destination,
        )

        # Ask the QA model over the fleet + service facts. Its answer is either
        # a concrete vehicle (matched below) or a general fact sentence.
        candidate = None
        qa_answer = ""
        qa_conf = 0.0
        try:
            qa = answerer.answer(transcript, fleet.context_text(destination))
            qa_answer, qa_conf = qa["answer"], qa["confidence"]
            candidate = fleet.match(qa_answer)
            logger.info("QA answer=%r conf=%s -> %s", qa_answer, qa_conf, candidate and candidate["driver"])
        except Exception as exc:
            logger.warning("QA failed (%s); falling back to fleet heuristics", exc)

        # A "general" answer: a confident span that is NOT a vehicle. Short
        # low-confidence fragments ("fastest vehicle", conf 0.09) are rejected
        # so the model never quotes a random snippet as an answer.
        words = len(qa_answer.split())
        qa_general = bool(qa_answer) and candidate is None and (
            (words >= 3 and qa_conf >= 0.05) or qa_conf >= 0.30
        )

        if candidate is None and intent in ("book", "compare") and fleet.available():
            candidate = fleet.best(criterion, vtype)
        # Honour an explicitly requested vehicle type over the QA pick
        # ("cheap AUTO" must not book a bike, whatever the QA model extracted).
        elif candidate is not None and vtype and candidate["vehicle_type"] != vtype:
            typed = fleet.best(criterion, vtype)
            if typed:
                candidate = typed

        out["qa_answer"], out["qa_confidence"], out["qa_general"] = qa_answer, qa_conf, qa_general
        out["candidate"] = candidate
        return out

    def route_after_understand(state: RidesaathiState) -> str:
        if state.get("intent") == "book" and state.get("candidate") and not state.get("error"):
            return "book"
        return "respond"

    def book_node(state: RidesaathiState) -> dict:
        candidate = state["candidate"]
        try:
            booking = fleet.book(candidate["id"])
            logger.info("Booked %s for %s", candidate["driver"], state.get("destination"))
            return {"booking": booking, "intent": "booked"}
        except (KeyError, ValueError) as exc:
            # Vehicle left the pool / already taken — pick the next best one.
            logger.info("Booking %s failed (%s); re-selecting", candidate.get("id"), exc)
            replacement = fleet.best(state.get("criterion") or "balanced", state.get("vtype"))
            if replacement:
                booking = fleet.book(replacement["id"])
                return {"booking": booking, "intent": "booked", "candidate": replacement}
            return {"error": "no_vehicles", "candidate": None}

    def respond_node(state: RidesaathiState) -> dict:
        response = compose_response(
            fleet=fleet,
            lang=state.get("lang", "en"),
            state=state,
        )
        out = {"response": response}
        # If we only *suggested* a ride, expose it for the one-tap Book button.
        if state.get("intent") == "compare" and state.get("candidate") and not state.get("booking"):
            c = state["candidate"]
            out["confirm"] = {
                "taxi_id": c["id"],
                "driver": c["driver"],
                "vehicle_type": c["vehicle_type"],
                "plate": c["plate"],
                "fare": c["fare"],
                "eta_minutes": c["eta_minutes"],
            }
        return out

    graph = StateGraph(RidesaathiState)
    graph.add_node("transcribe", transcribe_node)
    graph.add_node("understand", understand_node)
    graph.add_node("book", book_node)
    graph.add_node("respond", respond_node)
    graph.add_edge(START, "transcribe")
    graph.add_edge("transcribe", "understand")
    graph.add_conditional_edges(
        "understand",
        route_after_understand,
        {"book": "book", "respond": "respond"},
    )
    graph.add_edge("book", "respond")
    graph.add_edge("respond", END)
    return graph.compile()


# ------------------------------------------------------------ response text

def _money(n: int) -> str:
    return f"₹{n}"


def _taxi_line(t: dict) -> str:
    return (
        f"{t['driver']}'s {t['vehicle_type']} ({t['plate']}), "
        f"fare {_money(t['fare'])}, arriving in {t['eta_minutes']} minutes, "
        f"rated {t['rating']}★"
    )


def compose_response(fleet: TaxiFleet, lang: str, state: RidesaathiState) -> str:
    hi = lang == "hi"
    dest = state.get("destination")
    dest_txt = dest or ("आपकी जगह" if hi else "your place")

    err = state.get("error")
    if err == "no_speech":
        return (
            "मैं आपकी आवाज़ नहीं सुक पाया। कृपया फिर से बोलें।\n"
            "I could not catch your voice. Please try again."
        ) if hi else (
            "I could not catch your voice. Please tap the mic and speak a little louder."
        )
    if err == "asr_failed":
        return (
            "माफ़ करें, अभी आपकी आवाज़ सुनने में समस्या हो रही है। कृपया दोबारा कोशिश करें।\n"
            "Sorry, I couldn't process your voice just now. Please try again."
        ) if hi else "Sorry, I couldn't process your voice just now. Please try again."
    if err:
        return (
            "अभी कोई वाहन उपलब्ध नहीं है। थोड़ी देर बाद दोबारा पूछें।\n"
            "No vehicles are available right now. Please try again in a minute."
        ) if hi else "No vehicles are available right now. Please try again in a minute."

    booking = state.get("booking")
    if booking:
        t = booking["taxi"]
        if hi:
            return (
                f"बुकिंग पक्की हो गई! 🚕 {t['driver']} का {t['vehicle_type']} ({t['plate']}) "
                f"{dest_txt} के लिए आप को पिकअप करने आ रहा है। किराया {_money(t['fare'])}, "
                f"{t['eta_minutes']} मिनट में पहुँचेगा। ड्राइवर नंबर: {booking['driver_phone']}। "
                f"आपके परिवार ({booking['family_notify']['name']}, {booking['family_notify']['phone']}) "
                f"को भी बुकिंग की जानकारी भेज दी गई है। बुकिंग ID: {booking['booking_id']}। शुभ यात्रा! 🙏"
            )
        return (
            f"Booking confirmed! 🚕 {t['driver']}'s {t['vehicle_type']} ({t['plate']}) is on its way "
            f"to pick you up for {dest_txt}. Fare: {_money(t['fare'])}, arriving in "
            f"{t['eta_minutes']} minutes. Driver: {booking['driver_phone']}. I've also sent a "
            f"booking update to your family ({booking['family_notify']['name']}, "
            f"{booking['family_notify']['phone']}). Booking ID: {booking['booking_id']}. Safe travels! 🙏"
        )

    def _greet() -> str:
        if hi:
            return (
                "नमस्ते! मैं RideSaathi हूँ। मुझे बताइए आप कहाँ जाना चाहते हैं। "
                "जैसे 'अस्पताल ले चलो, सस्ता ऑटो बुक कर दो'।"
            )
        return (
            "Namaste! I'm RideSaathi. Tell me where you want to go. For example: "
            "'take me to the hospital, book a cheap auto'."
        )

    if state.get("intent") == "greet" and not state.get("candidate"):
        return _greet()

    # If the QA model answered a general question, lead with that answer.
    qa_ans = (state.get("qa_answer") or "").strip()
    general = bool(state.get("qa_general")) and qa_ans
    answer = (
        f"आपके सवाल का जवाब: {qa_ans}।"
        if hi
        else f"Here's what I found: {qa_ans}."
    ) if general else None

    c = state.get("candidate")
    if c:
        if hi:
            ride = (
                f"ज़रूर! {dest_txt} के लिए अब सबसे अच्छा ऑप्शन है {_taxi_line(c)}। "
                f"'बुक करो' बोलिए या नीचे 'Book this ride' बटन दबाइए, मैं ड्राइवर से पक्का कर दूँगा।"
            )
        else:
            ride = (
                f"Sure! The best option for {dest_txt} right now: {_taxi_line(c)}. "
                f"Say 'book it' or tap the 'Book this ride' button and I'll confirm it with the driver."
            )
        return answer + "\n\n" + ride if answer else ride

    if answer:
        tail = (
            "। मैं आपकी राइड बुक करने में भी मदद कर सकता हूँ।"
            if hi
            else " I can also book a ride for you, if you'd like."
        )
        return answer + tail

    return _greet()
