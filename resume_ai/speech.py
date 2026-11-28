"""Local speech-to-text with faster-whisper (Claude doesn't accept audio input).

Runs entirely on your machine - audio is never uploaded. The model (~150 MB
for 'base') downloads once on first use.
"""

from __future__ import annotations

import os
from functools import lru_cache


@lru_cache(maxsize=1)
def _model():
    from faster_whisper import WhisperModel

    size = os.getenv("WHISPER_MODEL_SIZE", "base.en")  # tiny.en | base.en | small.en | medium.en
    return WhisperModel(size, device="cpu", compute_type="int8")


def transcribe(audio_path: str) -> str:
    segments, _info = _model().transcribe(audio_path, vad_filter=True, beam_size=5)
    return " ".join(s.text.strip() for s in segments).strip()
