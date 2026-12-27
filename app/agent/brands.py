"""Per-brand configuration (G2): tone, allowed actions, languages."""
from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.config import get_settings

ACTIONS = ("reattempt", "address_update", "prepaid", "rto")
LANGS = ("en", "hinglish", "hi", "ta")
_lock = threading.Lock()
_cache: dict[str, Any] | None = None


@dataclass
class BrandConfig:
    name: str
    tone: str = "friendly"
    allowed_actions: list[str] = field(default_factory=lambda: list(ACTIONS))
    languages: list[str] = field(default_factory=lambda: list(LANGS))
    fallback_language: str = "en"
    max_reschedule_changes: int = 1
    display_name: str | None = None

    @property
    def label(self) -> str:
        return self.display_name or self.name

    def allows(self, action: str) -> bool:
        return action in self.allowed_actions

    def lang(self, wanted: str) -> str:
        return wanted if wanted in self.languages else self.fallback_language


def _path() -> Path:
    return Path(get_settings().brands_config_path)


def load_raw() -> dict[str, Any]:
    global _cache
    with _lock:
        if _cache is None:
            try:
                _cache = json.loads(_path().read_text(encoding="utf-8"))
            except FileNotFoundError:
                _cache = {"default": {}, "brands": {}}
        return _cache


def validate(raw: dict[str, Any]) -> list[str]:
    errors = []
    if not isinstance(raw.get("default", {}), dict) or not isinstance(raw.get("brands", {}), dict):
        return ["'default' and 'brands' must be objects"]
    entries = [("default", raw.get("default", {}))] + list(raw.get("brands", {}).items())
    for name, cfg in entries:
        if not isinstance(cfg, dict):
            errors.append(f"{name}: must be an object")
            continue
        if "tone" in cfg and cfg["tone"] not in ("friendly", "formal"):
            errors.append(f"{name}: tone must be friendly or formal")
        for a in cfg.get("allowed_actions", []):
            if a not in ACTIONS:
                errors.append(f"{name}: unknown action {a}")
        for lg in cfg.get("languages", []):
            if lg not in LANGS:
                errors.append(f"{name}: unknown language {lg}")
        if "languages" in cfg and not cfg["languages"]:
            errors.append(f"{name}: languages cannot be empty")
        if "fallback_language" in cfg and cfg["fallback_language"] not in LANGS:
            errors.append(f"{name}: bad fallback_language")
    return errors


def save_raw(raw: dict[str, Any]) -> None:
    global _cache
    errs = validate(raw)
    if errs:
        raise ValueError("; ".join(errs))
    with _lock:
        _path().write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
        _cache = raw


def get(brand: str) -> BrandConfig:
    raw = load_raw()
    merged: dict[str, Any] = {}
    merged.update({k: v for k, v in (raw.get("default") or {}).items() if not k.startswith("_")})
    merged.update(raw.get("brands", {}).get(brand, {}) or {})
    known = {f for f in BrandConfig.__dataclass_fields__ if f != "name"}
    return BrandConfig(name=brand, **{k: v for k, v in merged.items() if k in known})
