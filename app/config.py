from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(ROOT / ".env"), extra="ignore")

    # LLM
    openai_api_key: str = ""
    llm_model: str = "gpt-6-luna"
    llm_enabled: bool = True
    llm_reasoning_effort: str = "low"
    llm_timeout_s: float = 15.0
    # gpt-6-luna standard pricing, USD per 1M tokens (developers.openai.com/api/docs/pricing)
    llm_usd_per_m_input: float = 0.10
    llm_usd_per_m_output: float = 0.50
    usd_to_inr: float = 86.0

    # WhatsApp (Meta INR rate card, effective 1 Oct 2026): utility template message, before GST
    wa_inr_per_template_msg: float = 0.115
    wa_inr_per_service_msg: float = 0.115
    gst_rate: float = 0.18
    voice_inr_per_call: float = 0.60

    # TMS
    tms_base_url: str = "https://d2fx6o52qv8n2b.cloudfront.net"
    tms_api_key: str = ""
    tms_rate_per_min: int = 28  # TMS limit is 30/min/key; keep headroom
    tms_low_priority_reserve: int = 8  # tokens kept free for writes / live chats
    tms_timeout_s: float = 10.0
    tms_write_deadline_s: float = 45.0

    # App
    app_secret: str = "dev-secret-change-me"
    ops_password: str = "revive-demo"
    database_url: str = f"sqlite:///{(ROOT / 'data' / 'revive.db').as_posix()}"
    public_base_url: str = ""
    eval_hooks_enabled: bool = True
    workers_enabled: bool = True
    brands_config_path: str = str(ROOT / "config" / "brands.json")

    # Poller
    poll_interval_s: int = 60
    full_resync_every_s: int = 1800
    outreach_batch: int = 10
    outreach_max_age_hours: int = 168

    # Timers (minutes)
    reminder_after_min: float = 60
    voice_after_min: float = 30
    handoff_after_min: float = 30
    voice_enabled: bool = True
    timer_tick_s: int = 20


@lru_cache
def get_settings() -> Settings:
    return Settings()
