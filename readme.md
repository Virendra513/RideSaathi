# Ride Saathi

We are trying to build a docker application # RideSaathi – Voice-First Mobility Companion

Millions of elderly people, people with disabilities and rural communities across India struggle to book transportation independently. Whether travelling to hospitals, markets, workplaces or railway stations, they often find it difficult to navigate multiple apps, compare fares, enter locations and understand booking confirmations. This problem occurs during everyday travel, particularly for people with limited digital literacy or who are more comfortable speaking regional languages.

RideSaathi is a multilingual, AI-powered voice-first mobility assistant that allows anyone to plan, compare, book and manage journeys simply by speaking in their preferred Indian language. Users can say, "Take me to the hospital tomorrow morning. Find me an affordable ride with minimum walking." RideSaathi understands the request, confirms pickup and destination, discovers available cabs, autos and other connected transport options, and compares prices, estimated arrival times and journey convenience. It explains the best options through voice, obtains the user's approval, and completes the booking through an authorised provider. Users then receive booking confirmations, driver details and arrival notifications, with optional updates to a trusted family member.

Voice is the primary interface, not an additional feature. Users should not need to read complicated screens, type addresses or switch between multiple applications. They can communicate naturally in their mother tongue and complete the entire process through conversation.

Our long-term vision is to connect cabs, autos, bikes, buses, metros, trains and flights through one accessible voice interface, making independent travel possible for everyone.

*RideSaathi – One voice. Every journey. Accessible to everyone.*   

User cdna give voice annd ask for help by cliking some button it will answer in voice

So we have two llm which will be downloade in model file folder firsrt one is parakeet-tdt-0.6b-v3 which will convert real time voice from user to tnrnascrpit and onther llm is there xlm-roberta-qa which is QA llm will asnwer the query ; We nedd to create this applocation model will downlaodade awith compose  and app will work ; make some json which will have taxi information it will taxi bokked this no dat as per the user query; we do not have any taxi api so will make it work like this
; wisper .ipynb can be taken refrence to buil this application make frontend back end and docker compose. Use langcahin or lang graph to connect for realtime answering ; answer later in text and voice for user query;

---

##  Built — how it works

```
 Browser (mic button)                    Docker container (port 8000)
 ┌────────────────────┐   webm/ogg   ┌──────────────────────────────────────────┐
 │  app.js            │ ───────────► │ FastAPI  POST /api/ask                    │
 │  MediaRecorder     │              │        │                                 │
 │  speechSynthesis   │ ◄─────────── │  LangGraph pipeline:                      │
 │  (text + voice)    │  text+voice  │   transcribe → understand → book → respond│
 └────────────────────┘              │     Parakeet TDT   XLM-RoBERTa QA        │
                                     │     (voice→text)   (extracts taxi from   │
                                     │                     live fleet context)   │
                                     │  Simulated live fleet (data/taxi_fleet.json)
                                     └──────────────────────────────────────────┘
```

- **Voice in** — Parakeet TDT 0.6B v3 (`model/parakeet-tdt-0.6b-v3`), multilingual incl. Indian languages. Audio is decoded with ffmpeg, so webm/ogg/mp3 all work.
- **Understanding** — the fine-tuned `xlm-roberta-qa` answers the user's question *over a natural-language snapshot of the live fleet* (driver names, plates, fares, ETAs). It extracts the concrete vehicle, which is matched back to the fleet data. Multilingual keyword heuristics (Hindi/English/Tamil/Telugu/Kannada/Marathi) detect intent (book / cheap / fast / destination).
- **Taxi data** — no real taxi API exists, so `app/fleet.py` runs a **simulated live provider feed** seeded from `data/taxi_fleet.json`: every 5 s fares drift, ETAs wiggle, vehicles join/leave — exactly what a real provider API would return. Booking, driver details and the family-member notification all come from this feed.
- **Voice out** — the reply is returned as text **and** spoken by the browser (`speechSynthesis`, hi-IN/en-IN voice picked from the user's language).
- **LangGraph** — `app/graph.py` wires it as `transcribe → understand → (book) → respond`.

### Run it (Docker)

```bash
docker compose up --build
# → open http://localhost:8000
```

Models are read from `./model` and mounted read-only into the container — they are **not** downloaded at runtime. Model weights are too large for git (see `.gitignore`), so download them into the `model/` folder first:

```bash
# Parakeet TDT 0.6B v3 (ASR) → model/parakeet-tdt-0.6b-v3/
# XLM-RoBERTa QA              → model/xlm-roberta-qa/
```

### Try it

You can **speak or type** — both work the same way.

1. Speak (tap the mic, any Indian language) **or** type in the text box:
   - *"Take me to the hospital, book a cheap auto"*
   - *"मुझे अस्पताल ले चलो, सस्ता ऑटो बुक कर दो"*
   - *"Which cab is fastest?"*
   - or tap one of the quick-request chips.
2. RideSaathi answers **in text and voice**, then either books the ride
   (driver, plate, fare, ETA, driver phone, family update, booking ID) or shows a
   **"Book this ride"** button to confirm with one tap.
3. The board at the top shows the **live fleet** auto-refreshing every 5 s.
4. Open `http://localhost:8000/#demo` for a sample conversation (presentations).

### Useful endpoints

| Endpoint | What it does |
|---|---|
| `POST /api/ask` | multipart audio → transcript + reply (text + `tts_lang` for voice) |
| `POST /api/ask-text` | typed query (same pipeline) — `curl -X POST localhost:8000/api/ask-text -H 'content-type: application/json' -d '{"text":"book a cheap auto to the hospital"}'` |
| `POST /api/confirm` | one-tap booking `{ "taxi_id": "..." }` |
| `GET /api/fleet` | live fleet snapshot (the UI board) |
| `GET /api/health` | service + model readiness |

### Notes

- Image uses **CPU torch** by default (~small image). For GPU: rebuild with CUDA torch (comment in `Dockerfile`) and uncomment the GPU block in `docker-compose.yml`.
- Models are lazy-loaded on first request; `/api/health` tells you when they're ready.
- `wisper.ipynb` was the reference notebook; this app is its productionised Docker form.