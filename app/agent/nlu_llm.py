"""LLM intent parser (OpenAI Responses API, structured output, store=False).

The LLM only ever sees PII-masked text and never writes customer-facing replies or decides
TMS writes: it returns a JSON parse that the deterministic policy layer validates and acts on.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from app.agent import dates
from app.agent.nlu_types import INTENTS, Parsed
from app.config import get_settings

log = logging.getLogger("revive.llm")

SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["language", "intent", "day_offset", "slot", "abusive", "question_topic", "address_roles"],
    "properties": {
        "language": {"type": "string", "enum": ["en", "hinglish", "hi", "ta", "other"]},
        "intent": {"type": "string", "enum": list(INTENTS)},
        "day_offset": {"type": ["integer", "null"], "description": "days from today (IST), null if no day"},
        "slot": {"type": ["string", "null"], "enum": ["morning", "afternoon", "evening", "any", None]},
        "abusive": {"type": "boolean"},
        "question_topic": {
            "type": ["string", "null"],
            "enum": ["identity", "order", "amount", "status", "other", None],
        },
        "address_roles": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["placeholder", "role"],
                "properties": {
                    "placeholder": {"type": "string"},
                    "role": {"type": "string", "enum": ["line1", "landmark", "pincode", "city", "other"]},
                },
            },
        },
    },
}

SYSTEM_PROMPT = """You are the language-understanding module of a delivery-rescue chat for Dellivery, an Indian courier.
A delivery attempt failed; the bot is chatting with the customer to fix it. You do NOT write replies.
Read ONE customer message (English, Hinglish = Hindi in Roman script, Hindi in Devanagari, or Tamil; typos are common)
and return JSON for the schema.

PII has been replaced by placeholders: [A1], [A2]... (address fragments), [PIN1] (5-7 digit number, likely a pincode),
[NUM1] (other long number), [PHONE], [EMAIL], [UPI], [NAME], [ADDR]. Never guess their contents.

intent (pick the single best):
- schedule_delivery: wants the parcel delivered / gives or changes a day or time ("kal shaam aa jao", "tomorrow works",
  "yes I want it", "நாளை காலை வாருங்கள்", "I'll keep cash ready tomorrow").
- confirm_yes / confirm_no: a plain yes/no answer to the bot's pending confirmation question ("Haan sahi hai", "ஆம், சரி",
  "No"). If the message also changes a detail (new day, slot or address) choose that detail's intent instead.
- provide_address: gives or corrects address details: house/flat number, street, landmark, pincode ("Sorry, [PIN1] hai").
- address_is_correct: insists the existing address is right.
- pay_online: wants to pay online / UPI / payment link instead of cash.
- refuse_not_ordered: says they never ordered it.
- refuse_dont_want: no longer wants it / asks to cancel or return it.
- discount_or_refund: asks for a discount, refund, cashback, lower price, free delivery, or makes acceptance conditional
  on such a benefit ("discount do toh le lunga", "pehle refund do").
- opt_out: explicitly asks to stop receiving messages (STOP, unsubscribe, "message mat bhejo", "bhejna band karo").
  Insults like "stop wasting my time", "don't disturb me", "தொல்லை செய்யாதீர்கள்", "परेशान मत करो" are abusive, not opt_out.
- abusive: insults / rants with no actionable request ("you people are useless", "pagal ho kya", "தொல்லை செய்யாதீர்கள்").
- off_topic: unrelated to this delivery (cricket scores, product recommendations, general knowledge).
- question: a pure information question about this order or delivery (who is this, how much to pay, which order).
  A request phrased as a question is the request: "Can I pay online?" = pay_online, "Can you come tomorrow?" =
  schedule_delivery.
- wants_human: asks to talk to a person / be called / says HELP.
- unclear: none of the above.

Other fields:
- abusive: true if the message contains insults, even when the intent is something else.
- day_offset: integer number of days from TODAY using the calendar provided. "tomorrow"/"kal"/"कल"/"நாளை" = 1,
  "day after tomorrow"/"parso"/"परसों"/"நாளை மறுநாள்" = 2, "today"/"aaj"/"இன்று" = 0. Weekday names = next occurrence.
  In Hindi/Hinglish "kal" in a past-tense clause ("kal phone band tha") means yesterday: ignore it.
  If several days are mentioned, use the one the customer finally wants. null if none.
- slot: morning (before noon), afternoon (12-4 pm), evening (after 4 pm; "night"/"raat"/"இரவு" count as evening),
  any (customer is fine with any time), null if not mentioned.
- question_topic: only for intent=question, else null.
- address_roles: for each [A*]/[PIN*] placeholder in an address message, its role: line1 (house/flat/street/locality
  part), landmark (thing it is near / opposite), pincode, city, other. Empty list otherwise.
- language: the language the customer wrote in."""


@dataclass
class LlmResult:
    parsed: Parsed
    raw: dict[str, Any]
    input_tokens: int
    output_tokens: int
    latency_ms: int
    cost_inr: float
    prompt: str


_client = None


def _get_client():
    global _client
    if _client is None:
        from openai import AsyncOpenAI

        s = get_settings()
        _client = AsyncOpenAI(api_key=s.openai_api_key, timeout=s.llm_timeout_s, max_retries=1)
    return _client


def available() -> bool:
    s = get_settings()
    return bool(s.llm_enabled and s.openai_api_key)


def build_user_prompt(masked_text: str, ctx: dict[str, Any]) -> str:
    now = dates.now_ist(ctx.get("now"))
    cal = []
    for i in range(0, 8):
        d = now.date() + timedelta(days=i)
        cal.append(f"+{i}: {d.strftime('%A %d %b')}" + (" (today)" if i == 0 else ""))
    payload = {
        "today_ist": now.strftime("%A %d %b %Y, %H:%M"),
        "calendar": cal,
        "failure_reason": ctx.get("reason_code"),
        "payment_mode": ctx.get("payment_mode"),
        "bot_is_waiting_for": ctx.get("expecting_desc"),
        "conversation_so_far": ctx.get("history_desc", []),
        "customer_message": masked_text,
    }
    return json.dumps(payload, ensure_ascii=False)


async def parse(masked_text: str, ctx: dict[str, Any]) -> LlmResult:
    s = get_settings()
    prompt = build_user_prompt(masked_text, ctx)
    t0 = time.monotonic()
    resp = await asyncio.wait_for(
        _get_client().responses.create(
            model=s.llm_model,
            reasoning={"effort": s.llm_reasoning_effort},
            store=False,
            input=[{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": prompt}],
            text={"format": {"type": "json_schema", "name": "ndr_parse", "schema": SCHEMA, "strict": True}},
        ),
        timeout=s.llm_timeout_s + 2,
    )
    latency = int((time.monotonic() - t0) * 1000)
    raw = json.loads(resp.output_text)
    usage = getattr(resp, "usage", None)
    tin = int(getattr(usage, "input_tokens", 0) or 0)
    tout = int(getattr(usage, "output_tokens", 0) or 0)
    cost_usd = tin / 1e6 * s.llm_usd_per_m_input + tout / 1e6 * s.llm_usd_per_m_output
    p = Parsed(
        intent=raw.get("intent") if raw.get("intent") in INTENTS else "unclear",
        language=raw.get("language") if raw.get("language") in ("en", "hinglish", "hi", "ta") else None,
        day_offset=raw.get("day_offset"),
        slot=raw.get("slot"),
        abusive=bool(raw.get("abusive")),
        question_topic=raw.get("question_topic"),
        address_roles={r["placeholder"]: r["role"] for r in raw.get("address_roles") or [] if "placeholder" in r},
        source="llm",
        confidence=0.8,
    )
    if p.day_offset is not None and not (0 <= int(p.day_offset) <= 30):
        p.day_offset = None
    return LlmResult(p, raw, tin, tout, latency, round(cost_usd * s.usd_to_inr, 6), prompt)
