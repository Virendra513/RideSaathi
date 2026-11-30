"""Simulated live taxi/vehicle fleet.

There is no real taxi-provider API behind RideSaathi yet, so this module keeps
an in-memory fleet that behaves like a *live* feed: on every tick fares drift
by a few rupees, ETAs wiggle by a minute, and vehicles occasionally join or
leave the pool. Anything a real provider API would return (available vehicles,
fares, ETAs, driver details, booking confirmation) is served from here, so the
rest of the app is written exactly as it would be against a real API.

The seed pool (driver names, plates, fare bands, destinations) lives in
data/taxi_fleet.json so the "provider data" can be edited without touching code.
"""

from __future__ import annotations

import json
import random
import re
import string
import threading
import time
import uuid
from pathlib import Path

DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "taxi_fleet.json"

DEFAULT_SEED = {
    "city": "Bengaluru",
    "currency": "INR",
    "driver_names": [
        "Ravi Kumar", "Suresh Yadav", "Anita Sharma", "Irfan Khan",
        "Lakshmi Devi", "Vikram Singh", "Kavitha Rao", "Deepak Verma",
        "Sunita Patil", "Mohammed Salim", "Priya Nair", "Arjun Reddy",
    ],
    "plate_states": ["KA", "TN", "MH", "DL", "TS", "KL"],
    "vehicle_mix": ["auto", "auto", "cab", "cab", "bike"],
    "fare_ranges": {"auto": [80, 180], "cab": [150, 350], "bike": [40, 90]},
    "family_members": ["Ramesh (son)", "Priya (daughter)", "Anil (nephew)", "Sita (sister)"],
    "seed_taxis": [
        {"driver": "Ravi Kumar", "vehicle_type": "auto", "plate": "KA 01 AB 1234", "fare": 145, "eta_minutes": 4, "rating": 4.8},
        {"driver": "Anita Sharma", "vehicle_type": "cab", "plate": "KA 05 CD 5678", "fare": 260, "eta_minutes": 3, "rating": 4.7},
        {"driver": "Suresh Yadav", "vehicle_type": "auto", "plate": "KA 02 EF 9012", "fare": 130, "eta_minutes": 6, "rating": 4.5},
        {"driver": "Kavitha Rao", "vehicle_type": "cab", "plate": "KA 03 GH 3456", "fare": 285, "eta_minutes": 5, "rating": 4.9},
        {"driver": "Irfan Khan", "vehicle_type": "bike", "plate": "KA 09 JK 7788", "fare": 60, "eta_minutes": 7, "rating": 4.6},
        {"driver": "Deepak Verma", "vehicle_type": "auto", "plate": "KA 07 LM 2345", "fare": 150, "eta_minutes": 8, "rating": 4.4},
    ],
}


class TaxiFleet:
    """A small, always-moving pool of vehicles, like a live provider feed."""

    TICK_SECONDS = 5.0

    def __init__(self, seed: dict | None = None):
        seed = seed or self._load_seed()
        self.city = seed.get("city", "Bengaluru")
        self.currency = seed.get("currency", "INR")
        self.driver_names = seed.get("driver_names", DEFAULT_SEED["driver_names"])
        self.plate_states = seed.get("plate_states", ["KA", "TN", "MH", "DL"])
        self.vehicle_mix = seed.get("vehicle_mix", ["auto", "cab"])
        self.fare_ranges = seed.get("fare_ranges", DEFAULT_SEED["fare_ranges"])
        self.family_members = seed.get("family_members", DEFAULT_SEED["family_members"])
        self.destinations = seed.get("destinations", [])

        self._lock = threading.Lock()
        with self._lock:
            seeds = seed.get("seed_taxis") or []
            self.taxis = [self._make_taxi(t) for t in seeds]
            while len(self.taxis) < 5:
                self.taxis.append(self._new_taxi())

        self._stop = False
        threading.Thread(target=self._loop, name="fleet-tick", daemon=True).start()

    # ------------------------------------------------------------------ setup

    @staticmethod
    def _load_seed() -> dict:
        try:
            return json.loads(DATA_FILE.read_text(encoding="utf-8"))
        except Exception:
            return dict(DEFAULT_SEED)

    @staticmethod
    def _make_taxi(t: dict) -> dict:
        return {
            "id": "t" + uuid.uuid4().hex[:10],
            "driver": t["driver"],
            "vehicle_type": t["vehicle_type"],
            "plate": t["plate"],
            "fare": int(t["fare"]),
            "eta_minutes": int(t["eta_minutes"]),
            "rating": round(float(t.get("rating", 4.5)), 1),
            "status": "available",
        }

    def _random_plate(self) -> str:
        st = random.choice(self.plate_states)
        letters = random.choice(string.ascii_uppercase) + random.choice(string.ascii_uppercase)
        return f"{st} {random.randint(1, 99):02d} {letters} {random.randint(1000, 9999)}"

    def _new_taxi(self) -> dict:
        vtype = random.choice(self.vehicle_mix)
        lo, hi = self.fare_ranges.get(vtype, (80, 200))
        return {
            "id": "t" + uuid.uuid4().hex[:10],
            "driver": random.choice(self.driver_names),
            "vehicle_type": vtype,
            "plate": self._random_plate(),
            "fare": random.randint(lo, hi),
            "eta_minutes": random.randint(2, 15),
            "rating": round(random.uniform(4.0, 5.0), 1),
            "status": "available",
        }

    # ------------------------------------------------------- live simulation

    def _loop(self) -> None:
        while not self._stop:
            time.sleep(self.TICK_SECONDS)
            self._tick()

    def _tick(self) -> None:
        """One beat of 'real-time': prices and ETAs move, fleet churns."""
        with self._lock:
            for t in self.taxis:
                if t["status"] == "booked":
                    # Trip finishes: the vehicle rejoins the pool after a
                    # few ticks, so a live feed never runs dry.
                    if random.random() < 0.15:
                        t["status"] = "available"
                    continue
                t["eta_minutes"] = max(1, min(25, t["eta_minutes"] + random.choice([-1, 0, 0, 1])))
                t["fare"] = max(20, t["fare"] + random.choice([-5, -5, 0, 0, 5, 5]))
            if len(self.taxis) < 9 and random.random() < 0.25:
                self.taxis.append(self._new_taxi())
            available = [t for t in self.taxis if t["status"] == "available"]
            away = [t for t in self.taxis if t["status"] == "away"]
            if available and away and random.random() < 0.30:
                random.choice(away)["status"] = "available"
            elif len(available) > 4 and random.random() < 0.12:
                random.choice(available)["status"] = "away"

    # ---------------------------------------------------------------- queries

    def available(self) -> list[dict]:
        with self._lock:
            return [dict(t) for t in self.taxis if t["status"] == "available"]

    def snapshot(self) -> list[dict]:
        with self._lock:
            return [dict(t) for t in self.taxis]

    def by_id(self, taxi_id: str) -> dict | None:
        with self._lock:
            t = next((t for t in self.taxis if t["id"] == taxi_id), None)
            return dict(t) if t else None

    def best(self, criterion: str = "balanced", vtype: str | None = None) -> dict | None:
        avail = self.available()
        if not avail:
            return None
        if vtype:
            preferred = [t for t in avail if t["vehicle_type"] == vtype]
            if preferred:  # honour the requested type; fall back to any otherwise
                avail = preferred
        if criterion == "cheap":
            return min(avail, key=lambda t: t["fare"])
        if criterion == "fast":
            return min(avail, key=lambda t: t["eta_minutes"])
        # "affordable with minimum walking": balance fare and ETA
        return min(avail, key=lambda t: (t["fare"] / 100.0) + t["eta_minutes"])

    def match(self, answer: str) -> dict | None:
        """Match an extractive QA span (e.g. a driver name or plate) to a taxi."""
        a = re.sub(r"\s+", " ", (answer or "")).strip().lower()
        if len(a) < 3:
            return None
        plate_a = re.sub(r"[^a-z0-9]", "", a)
        best, best_score = None, 0
        for t in self.available():
            score = 0
            name = t["driver"].lower()
            if name in a or a in name:
                score += len(name)
            plate = re.sub(r"[^a-z0-9]", "", t["plate"].lower())
            if plate and plate in plate_a:
                score += len(plate)
            if t["vehicle_type"] in a:
                score += 2
            if score > best_score:
                best, best_score = dict(t), score
        return best

    # --------------------------------------------------------------- booking

    def book(self, taxi_id: str) -> dict:
        with self._lock:
            taxi = next((t for t in self.taxis if t["id"] == taxi_id), None)
            if taxi is None:
                raise KeyError(taxi_id)
            if taxi["status"] == "booked":
                raise ValueError("already_booked")
            family = random.choice(self.family_members)
            booking = {
                "booking_id": "RS-" + uuid.uuid4().hex[:8].upper(),
                "provider": "RideSaathi Connected Fleet (demo)",
                "taxi": dict(taxi),
                "driver_phone": f"+91 9{random.randint(100_000_000, 999_999_999)}",
                "family_notify": {
                    "name": family,
                    "phone": f"+91 8{random.randint(10_000_000, 99_999_999)}",
                },
                "status": "confirmed",
            }
            taxi["status"] = "booked"
        return booking

    # -------------------------------------------------------- QA context text

    def context_text(self, destination: str | None = None) -> str:
        """Natural-language snapshot of the fleet and the service — the QA
        model's 'document'. Kept under the model's 512-token limit: vehicle
        lines are compact and the fleet is capped at 8 vehicles."""
        lines = [
            f"City: {self.city}. Currency: rupees (INR). "
            "Vehicles available near the user right now:"
        ]
        for t in self.available()[:8]:
            article = "an" if t["vehicle_type"][0] in "aeiou" else "a"
            lines.append(
                f"{t['driver']} drives {article} {t['vehicle_type']}, plate {t['plate']}, "
                f"fare {t['fare']} rupees, arriving in {t['eta_minutes']} minutes, "
                f"rating {t['rating']}."
            )
        avail = self.available()
        if avail:
            cheap = min(avail, key=lambda t: t["fare"])
            fast = min(avail, key=lambda t: t["eta_minutes"])
            lines.append(
                f"The cheapest vehicle right now is {cheap['driver']}'s {cheap['vehicle_type']} "
                f"at {cheap['fare']} rupees."
            )
            lines.append(
                f"The fastest vehicle right now is {fast['driver']}'s {fast['vehicle_type']} "
                f"arriving in {fast['eta_minutes']} minutes."
            )
        # General service facts, so the QA model can also answer general questions.
        facts = [
            f"RideSaathi is a voice assistant that helps book autos, cabs, and bikes in {self.city}."
        ]
        for v, (lo, hi) in self.fare_ranges.items():
            facts.append(
                f"{v.title()} fares in {self.city} are usually between {lo} and {hi} rupees."
            )
        facts += [
            "RideSaathi understands English, Hindi, Tamil, Telugu, Kannada, and Marathi.",
            "The user can ask to book a ride, compare fares, or find the fastest vehicle.",
            "Every booking gives the driver's name and phone number and notifies a family member.",
            "RideSaathi works with the RideSaathi Connected Fleet of verified partner drivers.",
            "Trips are safe because partner drivers are verified and the trip can be shared with family.",
        ]
        lines.extend(facts)
        if destination:
            lines.append(f"The user wants to go to: {destination}.")
        return " ".join(lines)

    def detect_destination(self, text: str) -> str | None:
        import difflib

        low = (text or "").lower()
        # pass 1: exact (word-boundary for ASCII, substring otherwise)
        for d in self.destinations:
            for alias in d.get("aliases", []):
                a = alias.lower()
                if a.isascii():
                    if re.search(rf"\b{re.escape(a)}\b", low):
                        return d["name"]
                elif a in low:
                    return d["name"]
        # pass 2: fuzzy — ASR often mangles place names phonetically
        # ("Spatali" for "aspataal")
        toks = [t for t in re.findall(r"[^\W_]+", low) if len(t) >= 4]
        for d in self.destinations:
            for alias in d.get("aliases", []):
                a = alias.lower()
                if len(a) < 4:
                    continue
                for t in toks:
                    if abs(len(t) - len(a)) > max(2, len(a) // 2):
                        continue
                    if difflib.SequenceMatcher(None, t, a).ratio() >= 0.78:
                        return d["name"]
        return None
