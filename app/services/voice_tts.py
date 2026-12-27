"""Text-to-speech for the simulated IVR call. Scripts carry brand + dates only (no PII). Cached."""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path

from app.config import ROOT, get_settings

log = logging.getLogger("revive.tts")
CACHE = ROOT / "data" / "tts_cache"
LANG_NAME = {"en": "Indian English", "hinglish": "Hindi (the text is romanised Hindi)", "hi": "Hindi", "ta": "Tamil"}


async def synth(text: str, lang: str) -> bytes | None:
    s = get_settings()
    if not s.openai_api_key or not text:
        return None
    CACHE.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(f"{lang}|{text}".encode()).hexdigest()[:32]
    path = CACHE / f"{key}.mp3"
    if path.exists():
        return path.read_bytes()
    try:
        from app.agent.nlu_llm import _get_client

        resp = await _get_client().audio.speech.create(
            model="gpt-4o-mini-tts",
            voice="coral",
            input=text[:1500],
            instructions=f"Speak in {LANG_NAME.get(lang, 'Indian English')}, warm and clear, like a courier call centre.",
            response_format="mp3",
        )
        data = resp.content if hasattr(resp, "content") else await resp.aread()
        Path(path).write_bytes(data)
        return data
    except Exception as exc:
        log.warning("tts failed: %s", type(exc).__name__)
        return None
