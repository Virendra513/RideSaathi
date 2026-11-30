"""Question-answering with the fine-tuned XLM-RoBERTa QA model (multilingual).

The user's spoken (or typed) question is answered *extractively* over a
natural-language snapshot of the live fleet, so the model returns concrete
details — driver names, plates, fares — which RideSaathi then matches back to
the vehicle data to drive the booking flow.
"""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path

logger = logging.getLogger("ridesaathi.qa")

MODEL_PATH = Path(os.environ.get("QA_MODEL_PATH", "/model/xlm-roberta-qa"))
MAX_LENGTH = 512


class QAAnswerer:
    def __init__(self, model_path: Path = MODEL_PATH):
        self.model_path = model_path
        self._tokenizer = None
        self._model = None
        self._lock = threading.Lock()

    def _ensure(self):
        if self._tokenizer is None:
            logger.info("Loading xlm-roberta-qa from %s ...", self.model_path)
            from transformers import AutoModelForQuestionAnswering, AutoTokenizer

            self._tokenizer = AutoTokenizer.from_pretrained(str(self.model_path))
            self._model = AutoModelForQuestionAnswering.from_pretrained(str(self.model_path))
            self._model.eval()
            logger.info("QA model ready.")
        return self._tokenizer, self._model

    @property
    def ready(self) -> bool:
        return self._tokenizer is not None

    def answer(self, question: str, context: str) -> dict:
        """Return {'answer': str, 'confidence': float}. Empty answer if none found."""
        import torch

        tokenizer, model = self._ensure()
        inputs = tokenizer(
            question,
            context,
            return_tensors="pt",
            truncation="only_second",
            max_length=MAX_LENGTH,
        )
        with self._lock, torch.no_grad():
            outputs = model(**inputs)

        ids = inputs["input_ids"][0]
        # Context starts after the question's tokens + the separator token.
        q_len = len(tokenizer.encode(question, add_special_tokens=True))
        ctx_start = q_len + 1

        start_idx = int(torch.argmax(outputs.start_logits).item())
        end_idx = int(torch.argmax(outputs.end_logits).item())
        if start_idx < ctx_start or end_idx < start_idx:
            return {"answer": "", "confidence": 0.0}
        start_idx = max(start_idx, ctx_start)

        tokens = ids[start_idx : end_idx + 1]
        answer = tokenizer.decode(tokens, skip_special_tokens=True).strip()

        start_prob = torch.softmax(outputs.start_logits, dim=-1)[0, start_idx].item()
        end_prob = torch.softmax(outputs.end_logits, dim=-1)[0, end_idx].item()
        return {"answer": answer, "confidence": round(start_prob * end_prob, 4)}
