"""Speech-to-text with NVIDIA Parakeet TDT 0.6B v3 (multilingual, incl. Indian languages).

The model ships with the repo under ./model and is mounted read-only into the
container at /model. Audio from the browser (webm/ogg/mp3) is decoded to 16 kHz
mono PCM with ffmpeg, then transcribed through the Hugging Face ASR pipeline.
"""

from __future__ import annotations

import logging
import os
import subprocess
import threading
from pathlib import Path

import numpy as np

logger = logging.getLogger("ridesaathi.asr")

MODEL_PATH = Path(os.environ.get("ASR_MODEL_PATH", "/model/parakeet-tdt-0.6b-v3"))
SAMPLE_RATE = 16000


def decode_audio(raw: bytes) -> np.ndarray:
    """Decode any ffmpeg-supported audio container to a 16 kHz mono float32 array."""
    proc = subprocess.run(
        [
            "ffmpeg", "-v", "error",
            "-i", "pipe:0",
            "-f", "s16le", "-ac", "1", "-ar", str(SAMPLE_RATE), "pipe:1",
        ],
        input=raw,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=60,
    )
    if proc.returncode != 0 or not proc.stdout:
        raise ValueError(f"could not decode audio: {proc.stderr.decode(errors='ignore')[:300]}")
    return np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0


class Transcriber:
    def __init__(self, model_path: Path = MODEL_PATH):
        self.model_path = model_path
        self._pipe = None
        self._lock = threading.Lock()

    def _ensure(self):
        if self._pipe is None:
            logger.info("Loading Parakeet TDT 0.6B v3 from %s ...", self.model_path)
            from transformers import pipeline

            self._pipe = pipeline(
                "automatic-speech-recognition",
                model=str(self.model_path),
            )
            logger.info("ASR model ready.")
        return self._pipe

    @property
    def ready(self) -> bool:
        return self._pipe is not None

    def transcribe(self, audio: bytes) -> str:
        pipe = self._ensure()
        waveform = decode_audio(audio)
        if waveform.size < SAMPLE_RATE // 10:  # less than 100 ms of audio
            return ""
        with self._lock:
            out = pipe(waveform)
        return (out.get("text") or "").strip()
