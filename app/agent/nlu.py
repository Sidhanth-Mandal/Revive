"""Rules + LLM cascade.

- Rules run first. Decisive rule hits (exact STOP, plain yes/no while confirming, discount asks)
  skip the LLM entirely.
- Otherwise the masked message goes to the LLM; its intent wins, with safety overrides
  (rules' opt-out and discount detections always stand).
- Day/slot: if rules found exactly one unambiguous day mention we keep it; with several
  mentions ("kal nahi, parso") we trust the LLM's reading.
- Addresses are always parsed locally from the original text; the LLM's placeholder roles only
  fill gaps (e.g. which fragment is the landmark).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from app.agent import masking, nlu_llm, nlu_rules
from app.agent.address import looks_like_address, parse_address
from app.agent.nlu_types import Parsed

log = logging.getLogger("revive.nlu")


@dataclass
class Understanding:
    parsed: Parsed
    rules: Parsed
    llm: nlu_llm.LlmResult | None = None
    masked: masking.Masked | None = None
    llm_error: str | None = None


def _day_mentions(p: Parsed) -> int:
    for n in p.notes:
        if n.startswith("day_mentions:"):
            return int(n.split(":")[1])
    return 0


async def understand(text: str, ctx: dict[str, Any], use_llm: bool = True) -> Understanding:
    rules = nlu_rules.parse(text)
    confirming = ctx.get("expecting") in ("confirm", "rto_confirm")
    if rules.decisive and (rules.intent not in ("confirm_yes", "confirm_no") or confirming):
        return Understanding(rules, rules)
    if not use_llm or not nlu_llm.available():
        return Understanding(rules, rules)

    m = masking.mask(text, ctx.get("customer_name"), ctx.get("address_line1"))
    if not m.safe:
        log.warning("masking leak check failed; using rules only")
        return Understanding(rules, rules, masked=m, llm_error="mask_unsafe")
    try:
        res = await nlu_llm.parse(m.text, ctx)
    except Exception as exc:  # timeout, API error, bad JSON -> rules fallback
        log.warning("llm parse failed: %s", type(exc).__name__)
        return Understanding(rules, rules, masked=m, llm_error=type(exc).__name__)

    llm = res.parsed
    merged = Parsed(source="rules+llm", confidence=0.85)
    merged.intent = llm.intent
    # Safety overrides: never let the LLM talk us out of an opt-out or a no-promise reply.
    if rules.intent in ("opt_out", "discount_or_refund"):
        merged.intent = rules.intent
    # Opt-out needs an explicit request (STOP / stop messaging). "Useless people, don't bother me" is abuse:
    # close politely, no opt-out write. Explicit stop-messaging phrases are caught by rules above.
    if llm.intent == "opt_out" and rules.intent != "opt_out" and (rules.abusive or rules.intent == "abusive"):
        merged.intent = "abusive"
    # If the LLM returns a weak intent but rules matched a concrete request, keep the rules' reading
    # ("Online pay kar sakta hoon kya?" is a request phrased as a question).
    concrete = {"pay_online", "refuse_not_ordered", "refuse_dont_want", "provide_address", "schedule_delivery",
                "wants_human"}
    if llm.intent in ("unclear", "question") and rules.intent in concrete:
        merged.intent = rules.intent
    elif llm.intent == "unclear" and rules.intent != "unclear":
        merged.intent = rules.intent
    merged.language = rules.language or llm.language
    merged.abusive = rules.abusive or llm.abusive
    merged.question_topic = llm.question_topic or rules.question_topic

    # day / slot
    if rules.day_offset is not None and llm.day_offset is not None and rules.day_offset != llm.day_offset:
        merged.notes.append("day_disagreement")
    if rules.has_day and (_day_mentions(rules) <= 1 or llm.day_offset is None):
        merged.day_offset, merged.weekday, merged.day_of_month = rules.day_offset, rules.weekday, rules.day_of_month
    elif llm.day_offset is not None:
        merged.day_offset = llm.day_offset
    merged.slot = rules.slot or llm.slot
    if llm.slot and rules.slot and llm.slot != rules.slot and _day_mentions(rules) > 1:
        merged.slot = llm.slot

    # address: local parse, LLM roles fill gaps
    if merged.intent == "provide_address" or rules.intent == "provide_address" or looks_like_address(text):
        ap = rules.address or parse_address(text)
        roles = llm.address_roles or {}
        if not ap.landmark:
            lm = [m.spans[k] for k, r in roles.items() if r == "landmark" and k in m.spans]
            if lm:
                ap.landmark = lm[0]
        if not ap.line1:
            parts = [m.spans[k] for k, r in roles.items() if r == "line1" and k in m.spans]
            if parts:
                ap.line1 = ", ".join(parts)
        if merged.intent == "provide_address" or ap.has_content:
            merged.address = ap
        merged.address_roles = roles
        if merged.intent in ("unclear", "schedule_delivery", "confirm_no") and ap.has_content:
            merged.intent = "provide_address"
    return Understanding(merged, rules, res, m)
