"""Ops metrics: contacted, resolved, rescued %, time to resolve, first-contact SLA, cost per rescue."""
from __future__ import annotations

import statistics
from collections import Counter, defaultdict
from typing import Any

from sqlalchemy import func, select

from app.config import get_settings
from app.db import Conversation, LlmCall, Message, Ndr, aware

RESCUE = {"reattempt", "address_update", "prepaid"}


def _minutes(a, b) -> float | None:
    if a is None or b is None:
        return None
    return (aware(b) - aware(a)).total_seconds() / 60.0


def _pct(n: int, d: int) -> float:
    return round(100.0 * n / d, 1) if d else 0.0


def compute(s, conv_filter: list | None = None) -> dict[str, Any]:
    st = get_settings()
    q = select(Conversation, Ndr).join(Ndr, Ndr.id == Conversation.ndr_pk)
    for f in conv_filter or []:
        q = q.where(f)
    rows = s.execute(q).all()
    conv_ids = [c.id for c, _ in rows]

    contacted = replied = resolved = rescued = rto = opted = needs_human = closed_polite = 0
    ttr, ttfc = [], []
    sla_ok = sla_n = 0
    by_reason: dict[str, Counter] = defaultdict(Counter)
    by_lang: dict[str, Counter] = defaultdict(Counter)
    outcomes = Counter()
    statuses = Counter()
    for c, n in rows:
        statuses[c.status] += 1
        if c.first_contact_at:
            contacted += 1
            by_reason[n.reason_code]["contacted"] += 1
            by_lang[c.language]["contacted"] += 1
        if c.last_customer_at:
            replied += 1
        is_rescued = bool(set(c.outcomes or []) & RESCUE) and c.outcome != "rto"
        if c.outcome in RESCUE | {"rto", "opt_out"}:
            resolved += 1
            m = _minutes(c.first_contact_at, c.resolved_at or c.closed_at)
            if m is not None:
                ttr.append(m)
        if is_rescued:
            rescued += 1
            by_reason[n.reason_code]["rescued"] += 1
            by_lang[c.language]["rescued"] += 1
        if c.outcome == "rto":
            rto += 1
        if c.opted_out:
            opted += 1
        if c.needs_human:
            needs_human += 1
        if c.outcome == "closed_politely":
            closed_polite += 1
        if c.outcome:
            outcomes[c.outcome] += 1
        # first-contact SLA only for NDRs we saw within 30 min of the failed attempt (live feed, not backlog)
        if c.first_contact_at and n.attempted_at:
            lag = _minutes(n.attempted_at, n.ingested_at)
            if lag is not None and lag <= 30:
                sla_n += 1
                fc = _minutes(n.attempted_at, c.first_contact_at)
                ttfc.append(fc)
                if fc is not None and fc <= 30:
                    sla_ok += 1

    llm_cost = 0.0
    n_template = n_service = n_voice = 0
    if conv_ids:
        for chunk_start in range(0, len(conv_ids), 500):
            chunk = conv_ids[chunk_start: chunk_start + 500]
            llm_cost += float(
                s.scalar(select(func.coalesce(func.sum(LlmCall.cost_inr), 0.0)).where(LlmCall.conversation_id.in_(chunk)))
                or 0.0
            )
            for billable, cnt in s.execute(
                select(Message.billable, func.count()).where(Message.conversation_id.in_(chunk),
                                                             Message.direction == "out").group_by(Message.billable)
            ).all():
                if billable == "template":
                    n_template += cnt
                elif billable == "service":
                    n_service += cnt
                elif billable == "voice":
                    n_voice += cnt
    wa_cost = (n_template * st.wa_inr_per_template_msg + n_service * st.wa_inr_per_service_msg) * (1 + st.gst_rate)
    voice_cost = n_voice * st.voice_inr_per_call
    total = llm_cost + wa_cost + voice_cost
    return {
        "conversations": len(rows),
        "contacted": contacted,
        "replied": replied,
        "reply_rate_pct": _pct(replied, contacted),
        "resolved": resolved,
        "rescued": rescued,
        "rescued_pct": _pct(rescued, contacted),
        "rto_confirmed": rto,
        "opted_out": opted,
        "needs_human": needs_human,
        "closed_politely": closed_polite,
        "median_time_to_resolve_min": round(statistics.median(ttr), 1) if ttr else None,
        "p90_time_to_resolve_min": round(sorted(ttr)[int(0.9 * (len(ttr) - 1))], 1) if ttr else None,
        "first_contact_sla_pct": _pct(sla_ok, sla_n) if sla_n else None,
        "median_first_contact_min": round(statistics.median([x for x in ttfc if x is not None]), 1) if ttfc else None,
        "outcomes": dict(outcomes),
        "statuses": dict(statuses),
        "by_reason": {k: dict(v) | {"rescued_pct": _pct(v["rescued"], v["contacted"])} for k, v in by_reason.items()},
        "by_language": {k: dict(v) | {"rescued_pct": _pct(v["rescued"], v["contacted"])} for k, v in by_lang.items()},
        "cost": {
            "llm_inr": round(llm_cost, 3),
            "whatsapp_inr": round(wa_cost, 2),
            "voice_inr": round(voice_cost, 2),
            "total_inr": round(total, 2),
            "messages": {"template": n_template, "service": n_service, "voice_calls": n_voice},
            "per_rescued_inr": round(total / rescued, 2) if rescued else None,
            "llm_per_rescued_inr": round(llm_cost / rescued, 4) if rescued else None,
            "assumptions": {
                "whatsapp_inr_per_template_msg": st.wa_inr_per_template_msg,
                "whatsapp_inr_per_service_msg": st.wa_inr_per_service_msg,
                "gst_rate": st.gst_rate,
                "voice_inr_per_call": st.voice_inr_per_call,
                "llm_model": st.llm_model,
                "llm_usd_per_m_tokens": [st.llm_usd_per_m_input, st.llm_usd_per_m_output],
                "usd_to_inr": st.usd_to_inr,
            },
        },
    }
