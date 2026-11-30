/* RideSaathi front-end: voice + text chat, live fleet board, spoken replies. */
"use strict";

const $ = (sel) => document.querySelector(sel);

let recorder = null;
let chunks = [];
let stream = null;
let recording = false;
let suggestedTaxi = null;
let busy = false;

/* ------------------------------------------------------------- helpers */

function setStatus(text, cls = "") {
  const el = $("#status");
  el.textContent = text;
  el.className = "status" + (cls ? " " + cls : "");
}

function addMsg(who, text) {
  const div = document.createElement("div");
  div.className = `msg ${who}`;
  div.textContent = text;
  $("#chat").appendChild(div);
  requestAnimationFrame(() => div.scrollIntoView({ behavior: "smooth", block: "end" }));
  return div;
}

function setBusy(v) {
  busy = v;
  $("#send").disabled = v;
  document.querySelectorAll("[data-q]").forEach((c) => (c.disabled = v));
}

/* Speak the reply with the browser's speech synthesis. Emojis and symbols
   are stripped first so the voice stays clean. */
function speak(text, lang) {
  if (!("speechSynthesis" in window) || !text) return;
  const clean = text
    .replace(/₹/g, " rupees ")
    .replace(/★/g, " star ")
    .replace(/[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}\u{FE0F}\u{2190}-\u{21FF}]/gu, "")
    .replace(/[—–-]{2,}/g, ", ")
    .replace(/\s{2,}/g, " ")
    .trim();
  if (!clean) return;
  const synth = window.speechSynthesis;
  synth.cancel();
  const u = new SpeechSynthesisUtterance(clean);
  u.lang = lang || "en-IN";
  u.rate = 0.95;
  const voices = synth.getVoices();
  const exact = voices.find((v) => v.lang.replace("_", "-") === u.lang);
  const partial = voices.find((v) => v.lang.toLowerCase().startsWith(u.lang.split("-")[0].toLowerCase()));
  if (exact) u.voice = exact;
  else if (partial) u.voice = partial;
  synth.speak(u);
}

/* --------------------------------------------------------------- health */

async function checkHealth() {
  try {
    const r = await fetch("/api/health");
    const d = await r.json();
    const pill = $("#health");
    if (d.status === "ok") {
      pill.textContent = `${d.city} • ${d.vehicles_available} live`;
      pill.className = "pill ok";
    } else {
      pill.textContent = "service error";
      pill.className = "pill bad";
    }
  } catch {
    const pill = $("#health");
    pill.textContent = "offline";
    pill.className = "pill bad";
  }
}
checkHealth();
setInterval(checkHealth, 20000);

/* --------------------------------------------------------- live location */

function setLoc(text, cls) {
  const el = $("#loc");
  el.textContent = text;
  el.className = "pill" + (cls ? " " + cls : "");
}

function locate() {
  if (!("geolocation" in navigator)) {
    setLoc("📍 location off", "bad");
    return;
  }
  setLoc("📍 locating…");
  navigator.geolocation.getCurrentPosition(
    async (pos) => {
      const { latitude: lat, longitude: lng } = pos.coords;
      const coords = `📍 ${lat.toFixed(2)}, ${lng.toFixed(2)}`;
      try {
        // Free keyless reverse geocode; fall back to raw coordinates if blocked
        const r = await fetch(
          `https://api.bigdatacloud.net/data/reverse-geocode-client?latitude=${lat}&longitude=${lng}&localityLanguage=en`
        );
        if (r.ok) {
          const g = await r.json();
          const city = g.city || g.locality || g.principalSubdivision || "";
          if (city) {
            setLoc(`📍 ${city}${g.countryCode ? ", " + g.countryCode : ""}`, "ok");
            return;
          }
        }
      } catch { /* offline: coordinates are fine */ }
      setLoc(coords, "ok");
    },
    () => setLoc("📍 location off", "bad"),
    { timeout: 8000, maximumAge: 300000 }
  );
}
locate();

/* ------------------------------------------------------------- fleet board */

const lastFare = {};

const isNarrow = () => window.matchMedia("(max-width: 640px)").matches;

async function refreshBoard() {
  try {
    const r = await fetch("/api/fleet");
    const d = await r.json();
    const wrap = $("#board-cards");
    wrap.innerHTML = "";
    // Desktop grid stays compact; the mobile row can scroll through all of them
    const taxis = isNarrow() ? d.taxis : d.taxis.slice(0, 6);
    for (const t of taxis) {
      const card = document.createElement("div");
      card.className = "card";
      const changed = lastFare[t.id] !== undefined && lastFare[t.id] !== t.fare;
      lastFare[t.id] = t.fare;
      const emoji = { auto: "🛺", cab: "🚕", bike: "🏍️" }[t.vehicle_type] || "🚗";

      if (t.status === "available") {
        card.innerHTML = `
          <div class="top"><span class="emoji">${emoji}</span>${t.vehicle_type} · ${t.plate}</div>
          <div class="driver">${t.driver}</div>
          <div class="fare ${changed ? "flash" : ""}">₹${t.fare}</div>
          <div class="row"><span>🕒 ${t.eta_minutes} min away</span><span>${t.rating}★</span></div>`;
      } else if (t.status === "away") {
        card.innerHTML = `
          <div class="top"><span class="emoji">${emoji}</span>${t.vehicle_type} · ${t.plate}</div>
          <div class="driver">${t.driver}</div>
          <div class="row away"><span>⏸ away</span><span>${t.rating}★</span></div>`;
      } else {
        card.innerHTML = `
          <div class="top"><span class="emoji">${emoji}</span>${t.vehicle_type} · ${t.plate}</div>
          <div class="driver">${t.driver}</div>
          <div class="row booked"><span>✅ booked</span><span>${t.rating}★</span></div>`;
      }
      wrap.appendChild(card);
    }
  } catch {
    /* backend warming up; retry on next tick */
  }
}
refreshBoard();
setInterval(refreshBoard, 5000);

/* ----------------------------------------------------------- reply handling */

function esc(s) {
  const div = document.createElement("div");
  div.textContent = s;
  return div.innerHTML;
}

/* Voice turn: transcript + the saved recording, playable right in the chat. */
function addVoiceMsg(d) {
  const div = document.createElement("div");
  div.className = "msg user voice";
  const label = d.transcript ? `You said: ${esc(d.transcript)}` : "voice message";
  div.innerHTML =
    `<span class="v-label">🎙️ ${label} <span class="v-saved">· saved</span></span>` +
    `<audio controls preload="none" src="/recordings/${esc(d.recording.audio)}"></audio>`;
  $("#chat").appendChild(div);
  requestAnimationFrame(() => div.scrollIntoView({ behavior: "smooth", block: "end" }));
  return div;
}

function handleReply(d) {
  if (d.recording && d.recording.audio) {
    addVoiceMsg(d);
  } else if (d.transcript) {
    addMsg("user", `You said: ${d.transcript}`);
  }
  if (d.response) {
    const div = addMsg("assistant", d.response);
    if (d.booking) renderBooking(d.booking, div);
  }
  speak(d.response, d.tts_lang);
  setStatus("Done. Ask me anything else, or tap the mic");
  refreshBoard();

  if (d.confirm) {
    suggestedTaxi = d.confirm;
    const btn = $("#book-btn");
    btn.hidden = false;
    btn.textContent = `✅ Book ${d.confirm.driver}'s ${d.confirm.vehicle_type} · ₹${d.confirm.fare}`;
  } else {
    $("#book-btn").hidden = true;
    suggestedTaxi = null;
  }
}

function renderBooking(b) {
  const sec = $("#booking");
  const t = b.taxi;
  sec.innerHTML = `
    <h3>✅ Booking confirmed · ${b.booking_id}</h3>
    <div class="item"><span class="k">Driver</span><span class="v">${t.driver} · ${t.vehicle_type}</span></div>
    <div class="item"><span class="k">Plate</span><span class="v">${t.plate}</span></div>
    <div class="item"><span class="k">Fare</span><span class="v">₹${t.fare}</span></div>
    <div class="item"><span class="k">Pickup</span><span class="v">~${t.eta_minutes} min</span></div>
    <div class="item"><span class="k">Driver number</span><span class="v">${b.driver_phone}</span></div>
    <div class="item"><span class="k">Family updated</span><span class="v">${b.family_notify.name} · ${b.family_notify.phone}</span></div>`;
  sec.hidden = false;
  requestAnimationFrame(() => sec.scrollIntoView({ behavior: "smooth", block: "nearest" }));
}

/* ------------------------------------------------------------------ text */

async function sendText(text) {
  text = (text || "").trim();
  if (!text || busy) return;
  addMsg("user", text);
  setBusy(true);
  setStatus("Thinking…", "busy");
  try {
    const r = await fetch("/api/ask-text", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ text }),
    });
    if (!r.ok) {
      let msg = `Something went wrong (HTTP ${r.status}). Please try again.`;
      try { const e = await r.json(); if (e.detail) msg = e.detail; } catch { /* keep default */ }
      setStatus(msg, "error");
      return;
    }
    handleReply(await r.json());
  } catch {
    setStatus("Network error. Is RideSaathi still running?", "error");
  } finally {
    setBusy(false);
  }
}

$("#send").addEventListener("click", () => {
  const q = $("#query");
  sendText(q.value);
  q.value = "";
});

$("#query").addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    sendText($("#query").value);
    $("#query").value = "";
  }
});

/* Chips in the dock AND the example buttons in the welcome card both carry data-q */
document.querySelectorAll("[data-q]").forEach((btn) =>
  btn.addEventListener("click", () => sendText(btn.dataset.q))
);

/* ------------------------------------------------------------------- mic */

const micBtn = $("#mic");

async function startRecording() {
  if (busy) return;
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    setStatus("The mic needs a secure page. Open via http://localhost:8009 (or HTTPS), or just type below.", "error");
    return;
  }
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch {
    setStatus("Microphone access denied. Allow mic access and try again.", "error");
    return;
  }
  recorder = new MediaRecorder(stream);
  chunks = [];
  recorder.ondataavailable = (e) => e.data.size && chunks.push(e.data);
  recorder.start();
  recording = true;
  micBtn.classList.add("recording");
  micBtn.setAttribute("aria-label", "Stop recording");
  setStatus("Listening… tap the mic when done");
}

function stopRecording() {
  if (!recorder || recorder.state !== "recording") return;
  recording = false;
  micBtn.classList.remove("recording");
  micBtn.setAttribute("aria-label", "Start recording");
  setStatus("Voice saved. Transcribing with the model…", "busy");
  setBusy(true);
  recorder.onstop = async () => {
    stream && stream.getTracks().forEach((t) => t.stop());
    const blob = new Blob(chunks, { type: recorder.mimeType || "audio/webm" });
    if (blob.size === 0) {
      setStatus("I didn't hear anything. Please try again.", "error");
      setBusy(false);
      return;
    }
    setStatus("Transcribing your voice…", "busy");
    const fd = new FormData();
    fd.append("file", blob, "recording.webm");
    try {
      const r = await fetch("/api/ask", { method: "POST", body: fd });
      if (!r.ok) {
        let msg = `Something went wrong (HTTP ${r.status}). Please try again.`;
        try { const e = await r.json(); if (e.detail) msg = e.detail; } catch { /* keep default */ }
        setStatus(msg, "error");
        return;
      }
      handleReply(await r.json());
    } catch {
      setStatus("Network error. Is RideSaathi still running?", "error");
    } finally {
      setBusy(false);
    }
  };
  recorder.stop();
}

micBtn.addEventListener("click", () => (recording ? stopRecording() : startRecording()));

/* ---------------------------------------------------------- one-tap booking */

$("#book-btn").addEventListener("click", async () => {
  if (!suggestedTaxi || busy) return;
  const btn = $("#book-btn");
  btn.hidden = true;
  addMsg("user", "Book it!");
  setStatus("Confirming your booking…", "busy");
  setBusy(true);
  try {
    const r = await fetch("/api/confirm", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ taxi_id: suggestedTaxi.taxi_id }),
    });
    if (!r.ok) {
      let msg = "Could not confirm the booking. Please try again.";
      try { const e = await r.json(); if (e.detail) msg = e.detail; } catch { /* keep default */ }
      setStatus(msg, "error");
      btn.hidden = false;
      return;
    }
    const d = await r.json();
    if (d.response) {
      const div = addMsg("assistant", d.response);
      if (d.booking) renderBooking(d.booking, div);
    }
    speak(d.response, d.tts_lang);
    setStatus("Booking done. Ask me anything else");
    suggestedTaxi = null;
    refreshBoard();
  } catch {
    setStatus("Could not confirm the booking. Please try again.", "error");
    btn.hidden = false;
  } finally {
    setBusy(false);
  }
});

/* Chrome sometimes loads voices lazily. */
if ("speechSynthesis" in window) window.speechSynthesis.onvoiceschanged = () => {};

/* Demo mode: open the page with #demo in the URL to see a sample conversation. */
if (location.hash === "#demo") {
  setTimeout(() => {
    addMsg("user", "Book a cheap auto to the hospital");
    addMsg(
      "assistant",
      "Booking confirmed! 🚕 Ravi Kumar's auto (KA 01 AB 1234) is on its way to pick you up " +
      "for City Hospital. Fare: ₹145, arriving in 4 minutes. Driver: +91 98765 43210. " +
      "I've also sent a booking update to your family (Ramesh (son), +91 87654 32109). " +
      "Booking ID: RS-DEMO1234. Safe travels! 🙏"
    );
  }, 400);
}
