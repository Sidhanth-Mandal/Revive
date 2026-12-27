"""Conversation orchestrator.

The LLM only *parses*. Everything that matters (what we promise, what we write to the TMS,
when we confirm) is decided here, deterministically, from a small state machine:

    opener -> collect (day/slot | address | payment choice | refusal) -> read-back confirmation
           -> idempotent TMS write-back -> outcome; one reminder on silence, then voice / desk.
"""
from __future__ import annotations

import logging
import secrets
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select

from app.agent import brands, dates, guard, nlu, nlu_rules, templates
from app.agent.address import city_for_pincode, has_house_number
from app.agent.lang import opener_language
from app.agent.nlu_types import Parsed
from app.agent.templates import SLOT_CHOICE, day_label, day_options, slot_name, t
from app.config import get_settings
from app.db import Conversation, LlmCall, Message, Ndr, OptOut, aware, session_scope, utcnow
from app.security import encrypt, keyed_hash
from app.services import runtime, timeline, writeback
from app.tms.client import TmsError

log = logging.getLogger("revive.engine")

RESCUE_OUTCOMES = {"reattempt", "address_update", "prepaid"}
TERMINAL_STATUSES = {"opted_out", "closed"}
REATTEMPT_NOTE = "Customer confirmed via Revive chat"


# --------------------------------------------------------------------------- state snapshot
@dataclass
class St:
    conv_id: str
    tenant_id: str
    awb: str
    is_eval: bool
    reason: str
    remark: str
    brand: brands.BrandConfig
    lang: str
    expecting: str
    status: str
    mode: str
    draft: dict[str, Any]
    counters: dict[str, Any]
    outcome: str | None
    outcomes: list[str]
    needs_human: bool
    handoff_reason: str | None
    opted_out: bool
    first_name: str
    item: str
    amount: int
    payment_mode: str
    line1: str
    city: str
    pincode: str
    phone_hash: str
    synthetic: bool
    out: list[tuple[str, str]] = field(default_factory=list)
    events: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    resolved_now: bool = False
    closed_now: bool = False

    def say(self, key: str, **kw: Any) -> None:
        kw.setdefault("brand", self.brand.label)
        kw.setdefault("item", self.item)
        kw.setdefault("amount", self.amount)
        kw.setdefault("awb", self.awb)
        self.out.append((key, t(key, self.lang, **kw)))

    def ev(self, type_: str, **detail: Any) -> None:
        self.events.append((type_, detail))


def _load(s, conv: Conversation, ndr: Ndr) -> St:
    b = brands.get(ndr.brand)
    return St(
        conv_id=conv.id, tenant_id=conv.tenant_id, awb=conv.awb, is_eval=conv.is_eval, reason=ndr.reason_code,
        remark=ndr.courier_remark or "", brand=b, lang=conv.language, expecting=conv.expecting, status=conv.status,
        mode=conv.mode, draft=dict(conv.draft or {}), counters=dict(conv.counters or {}), outcome=conv.outcome,
        outcomes=list(conv.outcomes or []), needs_human=conv.needs_human, handoff_reason=conv.handoff_reason,
        opted_out=conv.opted_out, first_name=(ndr.customer_name or "").split(" ")[0] or "there",
        item=ndr.item_name or "order", amount=ndr.cod_amount or 0, payment_mode=ndr.payment_mode or "COD",
        line1=ndr.line1, city=ndr.city, pincode=ndr.pincode, phone_hash=ndr.phone_hash, synthetic=ndr.synthetic,
    )


def _save(s, st: St, conv: Conversation, sender: str = "bot", billable: str = "service") -> list[str]:
    now = utcnow()
    conv.language, conv.expecting, conv.status, conv.mode = st.lang, st.expecting, st.status, st.mode
    conv.draft, conv.counters = dict(st.draft), dict(st.counters)
    conv.outcome, conv.outcomes = st.outcome, list(st.outcomes)
    conv.needs_human, conv.handoff_reason, conv.opted_out = st.needs_human, st.handoff_reason, st.opted_out
    if st.resolved_now and conv.resolved_at is None:
        conv.resolved_at = now
    if st.closed_now and conv.closed_at is None:
        conv.closed_at = now
    texts: list[str] = []
    for kind, text in st.out:
        problems = guard.check(text)
        if problems:  # templates never trip this; belt and braces
            timeline.add(s, st.tenant_id, st.awb, "guard_blocked", {"kind": kind, "problems": problems}, st.conv_id)
            continue
        s.add(Message(conversation_id=st.conv_id, direction="out", sender=sender, text=text, lang=st.lang, kind=kind,
                      billable=billable))
        texts.append(text)
    if texts:
        conv.last_outbound_at = now
        if st.expecting not in ("closed", "post_resolution", "human") and st.status not in TERMINAL_STATUSES:
            conv.waiting_since = now
        else:
            conv.waiting_since = None
    for type_, detail in st.events:
        timeline.add(s, st.tenant_id, st.awb, type_, detail, st.conv_id)
    return texts


# --------------------------------------------------------------------------- helpers
def _first(text: str) -> str:
    return (text or "").split(" ")[0]


def _reattempt(st: St) -> dict[str, Any]:
    return dict(st.draft.get("reattempt") or {})


def _day_str(iso: str, lang: str) -> str:
    return day_label(date.fromisoformat(iso), lang)


def _addr_text(addr: dict[str, Any], lang: str) -> str:
    near = {"en": "near", "hinglish": "near", "hi": "के पास", "ta": "அருகில்"}[lang]
    parts = [addr.get("line1") or ""]
    if addr.get("landmark"):
        lm = addr["landmark"]
        parts.append(f"{lm} {near}" if lang in ("hi", "ta") else f"{near} {lm}" if not lm.lower().startswith(("opposite", "behind", "beside", "next")) else lm)
    parts.append(f"{addr.get('city') or ''} {addr.get('pincode') or ''}".strip())
    return ", ".join(p for p in parts if p)


def _steer(st: St) -> None:
    d = st.draft
    if st.expecting == "post_resolution":
        st.say("all_set")
        return
    if st.reason == "ADDRESS_ISSUE" and not d.get("address_done") and not d.get("address_confirmed_same"):
        st.say("ask_address")
        st.expecting = "address"
    elif st.reason == "COD_NOT_READY" and not d.get("prepaid_done") and not d.get("booked") and st.expecting == "initial":
        st.say("steer_cod")
    elif st.reason == "CUSTOMER_REFUSED" and st.expecting == "initial":
        st.say("steer_refused")
    else:
        _ask_day_slot(st)


def _ask_day_slot(st: St, key: str = "ask_day_slot") -> None:
    st.say(key, options=day_options(st.lang), slots=SLOT_CHOICE[st.lang])
    st.expecting = "day_slot"


def _handoff(st: St, reason: str, say: bool = True) -> None:
    st.needs_human = True
    st.handoff_reason = reason
    if st.status not in TERMINAL_STATUSES:
        st.status = "handed_off"
    st.ev("handoff", reason=reason)
    if say:
        st.say("handoff_human")
        st.expecting = "human"


_OUTCOME_RANK = {"prepaid": 1, "address_update": 2, "reattempt": 3}


def _add_outcome(st: St, outcome: str) -> None:
    if outcome not in st.outcomes:
        st.outcomes.append(outcome)
    if outcome == "rto" or st.outcome not in _OUTCOME_RANK:
        st.outcome = outcome
    elif _OUTCOME_RANK.get(outcome, 0) > _OUTCOME_RANK[st.outcome]:
        st.outcome = outcome
    st.status = "resolved"
    st.resolved_now = True


def _llm_ctx(st: St, customer_name: str) -> dict[str, Any]:
    desc = {
        "day_slot": "which day and time slot to deliver",
        "slot": "the time slot (morning/afternoon/evening) for the chosen day",
        "day": "which day to deliver",
        "address": "full address: house/flat number, street, landmark and 6-digit pincode",
        "confirm": "a yes/no confirmation of: " + ", ".join(st.draft.get("pending") or []),
        "rto_confirm": "a yes/no confirmation that the order should be cancelled and returned",
        "initial": {
            "COD_NOT_READY": "whether to pay online (payment link) or have the courier come again for cash",
            "CUSTOMER_REFUSED": "whether the customer still wants the order (re-deliver) or wants it returned",
        }.get(st.reason, "a reply about the failed delivery"),
        "post_resolution": "nothing; the issue is already resolved",
        "change": "what the customer wants to change",
        "human": "the delivery desk to take over",
        "closed": "nothing; the chat was closed",
    }.get(st.expecting, st.expecting)
    return {
        "expecting": st.expecting, "expecting_desc": desc, "reason_code": st.reason,
        "payment_mode": st.payment_mode, "customer_name": customer_name, "address_line1": st.line1,
        "history_desc": st.counters.get("history", [])[-4:],
    }


# --------------------------------------------------------------------------- start
def _new_id() -> str:
    return "cv_" + secrets.token_hex(6)


def upsert_ndr(s, tenant_id: str, j: dict[str, Any], source: str, synthetic: bool = False) -> Ndr:
    row = s.scalars(select(Ndr).where(Ndr.tenant_id == tenant_id, Ndr.ndr_id == j["ndr_id"])).first()
    cust, addr = j.get("customer") or {}, j.get("address") or {}
    phone = str(cust.get("phone") or "")
    items = j.get("items") or [{}]
    attempted = None
    if j.get("attempted_at"):
        try:
            attempted = datetime.fromisoformat(j["attempted_at"].replace("Z", "+00:00"))
        except ValueError:
            attempted = None
    fields = dict(
        awb=j["awb"], brand=j.get("brand") or "", reason_code=j.get("reason_code") or "UNKNOWN",
        courier_remark=j.get("courier_remark") or "", attempt_no=int(j.get("attempt_no") or 1), attempted_at=attempted,
        payment_mode=j.get("payment_mode") or "COD", cod_amount=int(j.get("cod_amount") or 0),
        customer_name=cust.get("name") or "", phone_enc=encrypt(phone), phone_hash=keyed_hash(phone) if phone else "",
        phone_last4=phone[-4:], preferred_language=cust.get("preferred_language"), line1=addr.get("line1") or "",
        city=addr.get("city") or "", pincode=str(addr.get("pincode") or ""), item_name=items[0].get("name") or "",
        tms_status=j.get("status") or "open",
    )
    if row is None:
        row = Ndr(tenant_id=tenant_id, ndr_id=j["ndr_id"], source=source, synthetic=synthetic, **fields)
        s.add(row)
        s.flush()
        timeline.add(s, tenant_id, row.awb, "ndr_ingested",
                     {"ndr_id": row.ndr_id, "reason": row.reason_code, "remark": row.courier_remark, "source": source})
    else:
        for k, v in fields.items():
            setattr(row, k, v)
    return row


def ndr_json_from_row(r: Ndr) -> dict[str, Any]:
    from app.security import decrypt

    return {
        "ndr_id": r.ndr_id, "awb": r.awb, "brand": r.brand, "reason_code": r.reason_code,
        "courier_remark": r.courier_remark, "attempt_no": r.attempt_no,
        "attempted_at": aware(r.attempted_at).isoformat() if r.attempted_at else None,
        "payment_mode": r.payment_mode, "cod_amount": r.cod_amount,
        "customer": {"name": r.customer_name, "phone": decrypt(r.phone_enc), "preferred_language": r.preferred_language},
        "address": {"line1": r.line1, "city": r.city, "pincode": r.pincode},
        "items": [{"name": r.item_name}], "status": r.tms_status,
    }


def _suppressed(s, tenant_id: str, ndr: Ndr, is_eval: bool) -> bool:
    keys = [f"awb:{ndr.awb}"]
    if not is_eval and not ndr.synthetic and ndr.phone_hash:
        keys.append(f"phone:{ndr.phone_hash}")
    return s.scalars(select(OptOut).where(OptOut.tenant_id == tenant_id, OptOut.scope_key.in_(keys))).first() is not None


def opener_text(st: St, ndr: Ndr) -> str:
    greet_key = "greet_formal" if st.brand.tone == "formal" else "greet_friendly"
    greet = t(greet_key, st.lang, name=st.first_name, brand=st.brand.label, item=st.item)
    detail = ""
    if st.reason == "ADDRESS_ISSUE":
        r = st.remark.lower()
        k = "addr_detail_house" if "house" in r else "addr_detail_pincode" if "pincode" in r else (
            "addr_detail_landmark" if "landmark" in r else None)
        detail = t(k, st.lang) if k else ""
    key = f"open_{st.reason}" if f"open_{st.reason}" in templates.T else "open_default"
    if st.reason == "CUSTOMER_REFUSED" and "not ordered" in st.remark.lower():
        key = "open_CUSTOMER_REFUSED_not_ordered"
    body = t(key, st.lang, options=day_options(st.lang), slots=SLOT_CHOICE[st.lang], amount=st.amount, detail=detail,
             brand=st.brand.label, item=st.item)
    return f"{greet} {body}\n{t('footer_stop', st.lang)}"


async def start_conversation(
    tenant_id: str, ndr_json: dict[str, Any], *, is_eval: bool, source: str, shipment: dict[str, Any] | None = None,
    synthetic: bool = False,
) -> tuple[str, list[str]]:
    with session_scope() as s:
        ndr = upsert_ndr(s, tenant_id, ndr_json, source, synthetic=synthetic)
        b = brands.get(ndr.brand)
        lang = opener_language(ndr.preferred_language, ndr.city, b.languages)
        conv = Conversation(
            id=_new_id(), tenant_id=tenant_id, ndr_pk=ndr.id, awb=ndr.awb, chat_token=secrets.token_urlsafe(18),
            is_eval=is_eval, language=lang, status="awaiting_reply", draft={}, counters={"history": []}, outcomes=[],
        )
        s.add(conv)
        s.flush()
        st = _load(s, conv, ndr)
        shp = shipment or {}
        if shp.get("next_attempt"):
            st.draft["booked"] = dict(shp["next_attempt"])
        if shp.get("payment_mode", "").upper().startswith("PREPAID"):
            st.payment_mode = "PREPAID"
            st.draft["prepaid_done"] = True
        timeline.add(s, tenant_id, ndr.awb, "conversation_started", {"language": lang, "source": source}, conv.id)
        if shp.get("opted_out") or _suppressed(s, tenant_id, ndr, is_eval or synthetic):
            st.status, st.opted_out, st.outcome, st.expecting = "opted_out", True, "opt_out", "closed"
            st.ev("outreach_suppressed", reason="customer opted out earlier")
            _save(s, st, conv)
            return conv.id, []
        if shp.get("status") in ("RTO_CONFIRMED", "DELIVERED"):
            st.status, st.expecting = "closed", "closed"
            st.ev("outreach_skipped", reason=f"shipment already {shp.get('status')}")
            _save(s, st, conv)
            return conv.id, []
        st.out.append(("opener", opener_text(st, ndr)))
        st.expecting = {"ADDRESS_ISSUE": "address", "COD_NOT_READY": "initial", "CUSTOMER_REFUSED": "initial"}.get(
            st.reason, "day_slot")
        st.counters["history"] = [f"bot opened the chat about failure reason {st.reason}"]
        texts = _save(s, st, conv, billable="template")
        conv.first_contact_at = utcnow()
        return conv.id, texts


# --------------------------------------------------------------------------- customer turn
async def handle_customer_message(conv_id: str, text: str) -> list[str]:
    async with runtime.conv_lock(conv_id):
        with session_scope() as s:
            conv = s.get(Conversation, conv_id)
            if conv is None:
                raise KeyError(conv_id)
            ndr = s.get(Ndr, conv.ndr_pk)
            s.add(Message(conversation_id=conv_id, direction="in", sender="customer", text=text[:2000]))
            conv.last_customer_at = utcnow()
            conv.waiting_since = None
            st = _load(s, conv, ndr)
            customer_name = ndr.customer_name
            if st.opted_out:
                timeline.add(s, st.tenant_id, st.awb, "message_after_opt_out_ignored", {}, conv_id)
                return []
        quick = nlu_rules.parse(text)
        if st.mode == "human" and quick.intent != "opt_out":
            with session_scope() as s:
                timeline.add(s, st.tenant_id, st.awb, "customer_message_during_takeover", {}, conv_id)
            return []
        und = await nlu.understand(text, _llm_ctx(st, customer_name), use_llm=get_settings().llm_enabled)
        p = und.parsed
        if und.llm is not None:
            with session_scope() as s:
                s.add(LlmCall(conversation_id=conv_id, model=get_settings().llm_model, masked_input=und.llm.prompt,
                              output=und.llm.raw, input_tokens=und.llm.input_tokens,
                              output_tokens=und.llm.output_tokens, cost_inr=und.llm.cost_inr,
                              latency_ms=und.llm.latency_ms, ok=True))
        elif und.llm_error:
            with session_scope() as s:
                s.add(LlmCall(conversation_id=conv_id, model=get_settings().llm_model,
                              masked_input=und.masked.text if und.masked else "", output={}, ok=False,
                              error=und.llm_error))
        st.ev("nlu_parsed", intent=p.intent, source=p.source, language=p.language, day_offset=p.day_offset,
              weekday=p.weekday, slot=p.slot, abusive=p.abusive,
              masked=und.masked.text if und.masked else None,
              flags=[n for n in p.notes if n == "day_disagreement"] or None)
        if p.language:
            st.lang = st.brand.lang(p.language)
        await decide(st, p)
        hist = st.counters.get("history", [])
        hist.append(f"customer intent: {p.intent}")
        hist += [f"bot sent: {k}" for k, _ in st.out]
        st.counters["history"] = hist[-8:]
        with session_scope() as s:
            conv = s.get(Conversation, conv_id)
            return _save(s, st, conv)


async def decide(st: St, p: Parsed) -> None:
    intent = p.intent
    d = st.draft
    if intent == "opt_out":
        await _do_opt_out(st)
        return
    if st.status == "closed":
        if intent in ("abusive", "unclear", "off_topic", "confirm_yes", "confirm_no", "question", "discount_or_refund"):
            st.ev("message_after_close_ignored", intent=intent)
            return
        if intent != "wants_human":
            st.status = "in_progress"
            st.expecting = "day_slot" if st.expecting == "closed" else st.expecting
    if intent == "wants_human":
        _handoff(st, "customer_requested_human")
        return
    if st.status == "awaiting_reply":
        st.status = "in_progress"
    if intent == "discount_or_refund":
        st.say("no_promise")
        st.ev("no_promise_reply")
        return
    if intent == "abusive":
        st.say("abusive_close")
        st.status, st.expecting, st.closed_now = "closed", "closed", True
        if not st.outcome:
            st.outcome = "closed_politely"
        return
    if intent == "off_topic":
        st.counters["off_topic"] = st.counters.get("off_topic", 0) + 1
        st.say("redirect")
        if st.counters["off_topic"] >= 3:
            _handoff(st, "repeated_off_topic")
        else:
            _steer(st)
        return
    if intent == "question":
        topic = p.question_topic or "other"
        key = {"amount": "answer_amount", "identity": "answer_identity", "order": "answer_order",
               "status": "answer_status"}.get(topic, "answer_identity")
        st.say(key)
        _steer(st)
        return
    if st.expecting in ("confirm", "rto_confirm"):
        if intent == "confirm_yes" or (
            st.expecting == "rto_confirm" and intent in ("refuse_not_ordered", "refuse_dont_want")
        ):
            await _execute_pending(st)
            return
        if intent == "confirm_no":
            d["pending"] = []
            if st.expecting == "rto_confirm":
                d.pop("rto_reason", None)
                st.say("keep_order", options=day_options(st.lang), slots=SLOT_CHOICE[st.lang])
                st.expecting = "day_slot"
            else:
                st.say("confirm_no")
                st.expecting = "change"
            return
    if intent == "schedule_delivery":
        await _on_schedule(st, p)
    elif intent == "provide_address":
        await _on_address(st, p)
    elif intent == "address_is_correct":
        await _on_address_correct(st)
    elif intent == "pay_online":
        await _on_pay_online(st, p)
    elif intent in ("refuse_not_ordered", "refuse_dont_want"):
        _on_refuse(st, intent)
    elif intent == "confirm_yes":
        await _on_bare_yes(st)
    elif intent == "confirm_no":
        _on_bare_no(st)
    else:
        _on_unclear(st)


def _merge_day_slot(st: St, p: Parsed) -> None:
    r = _reattempt(st)
    if p.has_day:
        dt = dates.resolve(p.day_offset, p.weekday, p.day_of_month)
        if dt:
            r["date"] = dt.isoformat()
    if p.slot == "any":
        r["slot_any"] = True
    elif p.slot:
        r["slot"] = p.slot
        r.pop("slot_any", None)
    st.draft["reattempt"] = r


async def _on_schedule(st: St, p: Parsed) -> None:
    if not st.brand.allows("reattempt"):
        _handoff(st, "reattempt_not_allowed_for_brand")
        return
    _merge_day_slot(st, p)
    d = st.draft
    if (st.reason == "ADDRESS_ISSUE" and not d.get("address_done") and not d.get("address_confirmed_same")
            and not d.get("address")):
        st.say("ask_address_first")
        st.expecting = "address"
        return
    await _advance(st)


async def _on_address(st: St, p: Parsed) -> None:
    if not st.brand.allows("address_update"):
        _handoff(st, "address_change_not_allowed_for_brand")
        return
    d = st.draft
    ap = p.address
    if ap is None or not ap.has_content:
        st.say("ask_address")
        st.expecting = "address"
        return
    addr = dict(d.get("address") or {})
    if ap.line1:
        addr["line1"] = ap.line1
    if ap.landmark:
        addr["landmark"] = ap.landmark
    if ap.city:
        addr["city"] = ap.city
    if p.has_day or p.slot:
        _merge_day_slot(st, p)
    if ap.invalid_pincode and not ap.pincode:
        addr.pop("pincode", None)
        d["address"] = addr
        d.setdefault("rejected_pincodes", []).append(ap.invalid_pincode)
        st.ev("pincode_rejected", pincode=ap.invalid_pincode, reason="not 6 digits")
        st.say("pincode_invalid", pin=ap.invalid_pincode)
        st.expecting = "address"
        return
    if ap.pincode:
        ok = await _pincode_ok(st, ap.pincode)
        if not ok:
            addr.pop("pincode", None)
            d["address"] = addr
            d.setdefault("rejected_pincodes", []).append(ap.pincode)
            st.counters["bad_pincode"] = st.counters.get("bad_pincode", 0) + 1
            if st.counters["bad_pincode"] >= 3:
                _handoff(st, "pincode_not_serviceable")
                return
            st.say("pincode_unserviceable", pin=ap.pincode)
            st.expecting = "address"
            return
        addr["pincode"] = ap.pincode
        addr["city"] = ap.city or city_for_pincode(ap.pincode, addr.get("city") or st.city)
    d["address"] = addr
    d["address_changed"] = True
    await _advance(st)


async def _pincode_ok(st: St, pin: str) -> bool:
    if len(pin) != 6 or not pin.isdigit() or pin[0] == "0":
        return False
    try:
        res = await runtime.tms(st.tenant_id).check_pincode(pin)
    except TmsError as exc:
        st.ev("pincode_check_unavailable", pincode=pin, code=exc.code)
        return True  # TMS will still validate on write (422 NOT_SERVICEABLE is handled)
    st.ev("pincode_checked", pincode=pin, valid=res.get("valid"), serviceable=res.get("serviceable"))
    return bool(res.get("valid")) and bool(res.get("serviceable"))


async def _on_address_correct(st: St) -> None:
    d = st.draft
    if st.reason == "ADDRESS_ISSUE" and not d.get("address_done"):
        d["address_confirmed_same"] = True
        st.ev("customer_says_address_correct")
        if "landmark" in st.remark.lower() and not (d.get("address") or {}).get("landmark") and not d.get("lm_asked"):
            d["lm_asked"] = True
            st.say("ask_landmark")
            st.expecting = "address"
            return
    await _advance(st)


async def _on_pay_online(st: St, p: Parsed) -> None:
    d = st.draft
    if p.slot and p.slot != "any":  # "pay now" is about paying; only an explicit slot is a delivery request
        _merge_day_slot(st, p)
    if not st.brand.allows("prepaid"):
        st.say("prepaid_not_allowed")
        _ask_day_slot(st)
        return
    if d.get("prepaid_done") or st.payment_mode != "COD":
        st.say("already_prepaid")
        await _advance(st)
        return
    d["prepaid"] = True
    await _advance(st)


def _on_refuse(st: St, intent: str) -> None:
    if not st.brand.allows("rto"):
        _handoff(st, "return_needs_desk")
        return
    st.draft["rto_reason"] = "customer_not_ordered" if intent == "refuse_not_ordered" else "customer_does_not_want"
    st.draft["pending"] = ["rto"]
    st.say("confirm_rto_not_ordered" if intent == "refuse_not_ordered" else "confirm_rto_dont_want")
    st.expecting = "rto_confirm"


async def _on_bare_yes(st: St) -> None:
    d = st.draft
    if st.expecting == "post_resolution":
        st.say("all_set")
        return
    if st.reason == "COD_NOT_READY" and st.expecting == "initial":
        st.say("steer_cod")
        return
    if st.reason == "ADDRESS_ISSUE" and not d.get("address_done") and not d.get("address"):
        st.say("ask_address")
        st.expecting = "address"
        return
    await _advance(st)


def _on_bare_no(st: St) -> None:
    if st.reason == "CUSTOMER_REFUSED" and st.expecting == "initial":
        st.say("steer_refused")
    elif st.expecting == "post_resolution":
        st.say("all_set")
    else:
        _on_unclear(st)


def _on_unclear(st: St) -> None:
    st.counters["unclear"] = st.counters.get("unclear", 0) + 1
    if st.counters["unclear"] >= 3:
        _handoff(st, "bot_could_not_understand")
        return
    st.say("clarify_menu")


def _address_missing(st: St, addr: dict[str, Any]) -> list[str]:
    d = st.draft
    missing = []
    if d.get("address_confirmed_same"):
        addr.setdefault("line1", st.line1)
        addr.setdefault("pincode", st.pincode)
        addr.setdefault("city", st.city)
    if not addr.get("line1") or not has_house_number(addr.get("line1")):
        if "Pincode mismatch" in st.remark and not addr.get("line1"):
            addr["line1"] = st.line1
        else:
            missing.append("line1")
    if not addr.get("pincode"):
        missing.append("pincode")
    if not addr.get("landmark") and not d.get("lm_asked"):
        missing.append("landmark")
    return missing


async def _advance(st: St) -> None:
    """Decide the next question or the read-back confirmation from the current draft."""
    d = st.draft
    r = _reattempt(st)
    if r.get("date"):
        dt = date.fromisoformat(r["date"])
        if r.get("slot_any") and not r.get("slot"):
            vs = dates.valid_slots(dt)
            if vs:
                r["slot"] = vs[0]
        chk = dates.check(dt, r.get("slot"))
        if not chk.ok:
            r.pop("date", None)
            d["reattempt"] = r
            last = dates.valid_days()[-1] if dates.valid_days() else dates.today_ist()
            st.say(f"date_{chk.reason}", options=day_options(st.lang), last_day=day_label(last, st.lang))
            st.ev("date_rejected", reason=chk.reason, requested=dt.isoformat())
            st.expecting = "day" if r.get("slot") else "day_slot"
            return
    d["reattempt"] = r

    addr = dict(d.get("address") or {})
    address_pending = bool(addr) and not d.get("address_done")
    if address_pending:
        missing = _address_missing(st, addr)
        d["address"] = addr
        if missing:
            asks = st.counters.get("address_asks", 0)
            if asks >= 2 and missing != ["landmark"]:
                _handoff(st, "address_incomplete")
                return
            st.counters["address_asks"] = asks + 1
            if "landmark" in missing:
                d["lm_asked"] = True
            if missing == ["landmark"]:
                st.say("ask_landmark")
            else:
                st.say("missing_intro", missing=", ".join(t(f"missing_{m}", st.lang) for m in missing))
            st.expecting = "address"
            return

    pending: list[str] = []
    if address_pending:
        pending.append("address")
    if d.get("prepaid") and not d.get("prepaid_done"):
        pending = ["prepaid"] + pending
    want = {"date": r.get("date"), "slot": r.get("slot")}
    if want["date"] and want["slot"]:
        if d.get("booked") == want and not pending:
            st.say("already_booked", day=_day_str(want["date"], st.lang), slot=slot_name(want["slot"], st.lang))
            st.expecting = "post_resolution"
            return
        if d.get("booked") != want and "prepaid" not in pending:
            pending.append("reattempt")
    elif not pending:
        if want["date"]:
            dt = date.fromisoformat(want["date"])
            vs = dates.valid_slots(dt)
            if len(vs) < 3:
                st.say("ask_slot_limited", day=day_label(dt, st.lang),
                       slots=f" {templates.OR[st.lang]} ".join(slot_name(x, st.lang) for x in vs))
            else:
                st.say("ask_slot", day=day_label(dt, st.lang))
            st.expecting = "slot"
            return
        if want["slot"]:
            st.say("ask_day", slot=slot_name(want["slot"], st.lang), options=day_options(st.lang))
            st.expecting = "day"
            return
    if not pending:
        if st.reason == "ADDRESS_ISSUE" and not d.get("address_done") and not d.get("address_confirmed_same"):
            st.say("ask_address")
            st.expecting = "address"
            return
        _ask_day_slot(st)
        return

    d["pending"] = pending
    if pending[0] == "prepaid":
        st.say("confirm_prepaid")
    elif pending == ["address"]:
        st.say("confirm_address", address=_addr_text(addr, st.lang))
    elif pending == ["address", "reattempt"]:
        st.say("confirm_address_and_slot", address=_addr_text(addr, st.lang),
               day=_day_str(want["date"], st.lang), slot=slot_name(want["slot"], st.lang))
    else:
        st.say("confirm_reattempt", day=_day_str(want["date"], st.lang), slot=slot_name(want["slot"], st.lang))
    st.ev("confirmation_requested", pending=pending)
    st.expecting = "confirm"


async def _execute_pending(st: St, actor: str = "bot") -> None:
    d = st.draft
    pending = list(d.get("pending") or [])
    d["pending"] = []
    for action in ("address", "prepaid", "reattempt", "rto"):
        if action not in pending:
            continue
        if action == "address":
            addr = d.get("address") or {}
            payload = {"line1": addr["line1"], "landmark": addr.get("landmark") or "",
                       "city": addr.get("city") or st.city, "pincode": addr["pincode"]}
            res = await writeback.execute(st.tenant_id, st.awb, "address", payload, st.conv_id, actor)
            if res.status in ("succeeded", "already"):
                d["address_done"] = True
                _add_outcome(st, "address_update")
                st.say("address_updated")
            elif not _handle_write_problem(st, res, "address"):
                return
        elif action == "prepaid":
            res = await writeback.execute(st.tenant_id, st.awb, "payment_mode", {"mode": "prepaid"}, st.conv_id, actor)
            if res.status in ("succeeded", "already"):
                d["prepaid_done"] = True
                d["payment_link"] = (res.response or {}).get("payment_link") or ""
                _add_outcome(st, "prepaid")
                st.say("prepaid_done", link=d["payment_link"] or "-")
            elif not _handle_write_problem(st, res, "prepaid"):
                return
        elif action == "reattempt":
            r = _reattempt(st)
            want = {"date": r["date"], "slot": r["slot"]}
            if d.get("booked") and d["booked"] != want:
                changes = st.counters.get("reschedule_changes", 0)
                if changes >= st.brand.max_reschedule_changes:
                    _handoff(st, "reschedule_change_limit")
                    return
                st.counters["reschedule_changes"] = changes + 1
            chk = dates.check(date.fromisoformat(want["date"]), want["slot"])
            if not chk.ok:  # time moved on between read-back and "yes"
                r.pop("date", None)
                d["reattempt"] = r
                st.say(f"date_{chk.reason}", options=day_options(st.lang), last_day="")
                st.expecting = "day"
                return
            payload = {**want, "note": REATTEMPT_NOTE}
            res = await writeback.execute(st.tenant_id, st.awb, "reattempt", payload, st.conv_id, actor)
            if res.status in ("succeeded", "already"):
                d["booked"] = want
                _add_outcome(st, "reattempt")
                st.say("booked", day=_day_str(want["date"], st.lang), slot=slot_name(want["slot"], st.lang))
            elif not _handle_write_problem(st, res, "reattempt"):
                return
        elif action == "rto":
            reason = d.get("rto_reason") or "customer_does_not_want"
            res = await writeback.execute(st.tenant_id, st.awb, "rto", {"reason": reason}, st.conv_id, actor)
            if res.status in ("succeeded", "already"):
                _add_outcome(st, "rto")
                st.say("rto_done")
                st.expecting = "closed"
                st.closed_now = True
                return
            elif not _handle_write_problem(st, res, "rto"):
                return
    # what next? After an address fix or prepaid switch the courier still needs a slot.
    r = _reattempt(st)
    want = {"date": r.get("date"), "slot": r.get("slot")}
    if (d.get("address_done") or d.get("prepaid_done")) and st.brand.allows("reattempt") and d.get("booked") != want:
        if r.get("date") or r.get("slot"):
            await _advance(st)
            return
        if not d.get("booked"):
            _ask_day_slot(st)
            return
    st.expecting = "post_resolution"


def _handle_write_problem(st: St, res: writeback.WriteResult, action: str) -> bool:
    """Returns True if the loop may continue with the next action."""
    d = st.draft
    if res.status == "pending":
        st.say("write_pending")
        st.status = "write_pending"
        d["awaiting_write"] = {"write_id": res.write_id, "action": action}
        st.expecting = "post_resolution"
        return False
    code = res.error_code or ""
    if action == "address" and code in ("NOT_SERVICEABLE", "BAD_PINCODE"):
        addr = d.get("address") or {}
        pin = addr.pop("pincode", "")
        d["address"] = addr
        st.say("pincode_unserviceable" if code == "NOT_SERVICEABLE" else "pincode_invalid", pin=pin)
        st.expecting = "address"
        return False
    if action == "reattempt" and code in ("SUNDAY", "BAD_DATE", "BAD_SLOT"):
        r = _reattempt(st)
        r.pop("date", None)
        d["reattempt"] = r
        reason = {"SUNDAY": "SUNDAY", "BAD_DATE": "TOO_FAR", "BAD_SLOT": "SLOT_PASSED"}[code]
        last = dates.valid_days()[-1] if dates.valid_days() else dates.today_ist()
        st.say(f"date_{reason}", options=day_options(st.lang), last_day=day_label(last, st.lang))
        st.expecting = "day"
        return False
    st.say("write_failed")
    _handoff(st, f"tms_write_failed:{action}:{code}", say=False)
    return False


async def _do_opt_out(st: St) -> None:
    res = await writeback.execute(st.tenant_id, st.awb, "opt_out", {}, st.conv_id)
    with session_scope() as s:
        scope = f"awb:{st.awb}" if (st.is_eval or st.synthetic or not st.phone_hash) else f"phone:{st.phone_hash}"
        exists = s.scalars(select(OptOut).where(OptOut.tenant_id == st.tenant_id, OptOut.scope_key == scope)).first()
        if not exists:
            s.add(OptOut(tenant_id=st.tenant_id, scope_key=scope, awb=st.awb))
    st.ev("opt_out", tms_write=res.status, scope="shipment" if scope.startswith("awb") else "phone")
    st.opted_out = True
    st.status, st.expecting, st.closed_now = "opted_out", "closed", True
    if st.outcome not in RESCUE_OUTCOMES and st.outcome != "rto":
        st.outcome = "opt_out"
    st.say("opt_out_done")


# --------------------------------------------------------------------------- background follow-ups
async def finalize_write(write_id: int, result: writeback.WriteResult) -> None:
    """A write that was 'pending' during the chat finished in the background: tell the customer."""
    from app.db import TmsWrite

    with session_scope() as s:
        w = s.get(TmsWrite, write_id)
        if not w or not w.conversation_id:
            return
        conv_id = w.conversation_id
    async with runtime.conv_lock(conv_id):
        with session_scope() as s:
            conv = s.get(Conversation, conv_id)
            ndr = s.get(Ndr, conv.ndr_pk)
            st = _load(s, conv, ndr)
            aw = st.draft.get("awaiting_write") or {}
            if aw.get("write_id") != write_id:
                return
            st.draft.pop("awaiting_write", None)
            action = aw.get("action")
            if result.status == "succeeded":
                if action == "address":
                    st.draft["address_done"] = True
                    _add_outcome(st, "address_update")
                    st.say("address_updated")
                elif action == "prepaid":
                    st.draft["prepaid_done"] = True
                    st.draft["payment_link"] = (result.response or {}).get("payment_link") or ""
                    _add_outcome(st, "prepaid")
                    st.say("prepaid_done", link=st.draft["payment_link"] or "-")
                elif action == "reattempt":
                    r = _reattempt(st)
                    st.draft["booked"] = {"date": r.get("date"), "slot": r.get("slot")}
                    _add_outcome(st, "reattempt")
                    st.say("booked", day=_day_str(r["date"], st.lang), slot=slot_name(r["slot"], st.lang))
                elif action == "rto":
                    _add_outcome(st, "rto")
                    st.say("rto_done")
            else:
                st.say("write_failed")
                _handoff(st, f"tms_write_failed:{action}", say=False)
            _save(s, st, conv)


def reminder_ask(st: St) -> str:
    if st.reason == "ADDRESS_ISSUE" and not st.draft.get("address_done"):
        return t("ask_address", st.lang)
    if st.reason == "COD_NOT_READY" and st.expecting == "initial":
        return t("steer_cod", st.lang)
    if st.reason == "CUSTOMER_REFUSED" and st.expecting == "initial":
        return t("steer_refused", st.lang)
    if st.expecting in ("confirm", "rto_confirm"):
        return {"en": "Please reply Yes or No.", "hinglish": "Haan ya Nahi mein reply kijiye.",
                "hi": "कृपया हाँ या नहीं में जवाब दें।", "ta": "ஆம் அல்லது இல்லை என்று பதில் அனுப்புங்கள்."}[st.lang]
    return t("ask_day_slot", st.lang, options=day_options(st.lang), slots=SLOT_CHOICE[st.lang])


async def send_reminder(conv_id: str) -> list[str]:
    async with runtime.conv_lock(conv_id):
        with session_scope() as s:
            conv = s.get(Conversation, conv_id)
            if conv.reminder_at or conv.opted_out or conv.mode == "human" or conv.status in TERMINAL_STATUSES:
                return []
            ndr = s.get(Ndr, conv.ndr_pk)
            st = _load(s, conv, ndr)
            st.out.append(("reminder", t("reminder", st.lang, brand=st.brand.label, ask=reminder_ask(st))))
            st.ev("reminder_sent")
            texts = _save(s, st, conv, billable="template")
            conv.reminder_at = utcnow()
            return texts


async def hand_to_desk_no_reply(conv_id: str) -> None:
    async with runtime.conv_lock(conv_id):
        with session_scope() as s:
            conv = s.get(Conversation, conv_id)
            if conv.opted_out or conv.status in TERMINAL_STATUSES or conv.needs_human:
                return
            ndr = s.get(Ndr, conv.ndr_pk)
            st = _load(s, conv, ndr)
            _handoff(st, "no_reply", say=False)
            if not st.outcome:
                st.outcome = "no_reply"
            _save(s, st, conv)
            conv.waiting_since = None


# --------------------------------------------------------------------------- voice (simulated IVR)
def _voice_days(st: St) -> list[date]:
    return [d for d in dates.valid_days() if dates.valid_slots(d)][:2]


def voice_prompt(st: St, step: str) -> str:
    if step == "menu":
        if st.reason == "ADDRESS_ISSUE":
            menu = t("voice_menu_address", st.lang)
        elif st.reason == "COD_NOT_READY":
            menu = t("voice_menu_cod", st.lang)
        else:
            days = _voice_days(st)
            d1 = day_label(days[0], st.lang) if days else "-"
            d2 = day_label(days[1], st.lang) if len(days) > 1 else d1
            menu = t("voice_menu_day", st.lang, d1=d1, d2=d2)
        return t("voice_script", st.lang, brand=st.brand.label, menu=menu)
    if step == "day":
        days = _voice_days(st)
        d1 = day_label(days[0], st.lang) if days else "-"
        d2 = day_label(days[1], st.lang) if len(days) > 1 else d1
        return t("voice_menu_day", st.lang, d1=d1, d2=d2)
    if step == "slot":
        return t("voice_menu_slot", st.lang)
    return ""


async def place_voice_call(conv_id: str) -> str | None:
    async with runtime.conv_lock(conv_id):
        with session_scope() as s:
            conv = s.get(Conversation, conv_id)
            if conv.voice_at or conv.opted_out or conv.mode == "human" or conv.status in TERMINAL_STATUSES:
                return None
            ndr = s.get(Ndr, conv.ndr_pk)
            st = _load(s, conv, ndr)
            script = voice_prompt(st, "menu")
            st.counters["voice"] = {"status": "ringing", "step": "menu"}
            st.ev("voice_call_placed", simulated=True, language=st.lang)
            st.out.append(("voice_call", script))
            _save(s, st, conv, sender="voice", billable="voice")
            conv.voice_at = utcnow()
            return script


async def voice_key(conv_id: str, digit: str) -> dict[str, Any]:
    """Customer pressed a key on the simulated call. Reuses the same confirm/write path."""
    async with runtime.conv_lock(conv_id):
        with session_scope() as s:
            conv = s.get(Conversation, conv_id)
            ndr = s.get(Ndr, conv.ndr_pk)
            st = _load(s, conv, ndr)
        v = dict(st.counters.get("voice") or {})
        if not v or v.get("status") == "ended" or st.opted_out:
            return {"prompt": "", "ended": True}
        step = v.get("step", "menu")
        prompt, ended = "", False
        st.ev("voice_input", step=step, digit=digit)
        if digit == "3" and step in ("menu", "day"):
            _handoff(st, "voice_requested_human", say=False)
            prompt, ended = t("handoff_human", st.lang), True
        elif step == "menu" and st.reason == "ADDRESS_ISSUE" and digit == "1":
            st.say("ask_address")
            st.expecting = "address"
            prompt, ended = t("ask_address", st.lang), True
        elif step == "menu" and st.reason == "COD_NOT_READY" and digit == "1":
            st.draft["prepaid"] = True
            st.draft["pending"] = ["prepaid"]
            await _execute_pending(st, actor="voice")
            prompt, ended = (st.out[-1][1] if st.out else ""), True
        elif step in ("menu", "day") and digit in ("1", "2") and not (st.reason == "ADDRESS_ISSUE"):
            if step == "menu" and st.reason == "COD_NOT_READY":
                v["step"], prompt = "day", voice_prompt(st, "day")
            else:
                days = _voice_days(st)
                if days:
                    chosen = days[0] if digit == "1" or len(days) == 1 else days[1]
                    v["date"], v["step"], prompt = chosen.isoformat(), "slot", voice_prompt(st, "slot")
        elif step == "slot" and digit in ("1", "2", "3"):
            slot = {"1": "morning", "2": "afternoon", "3": "evening"}[digit]
            chosen = date.fromisoformat(v["date"])
            if slot not in dates.valid_slots(chosen):
                prompt = voice_prompt(st, "slot")
            else:
                st.draft["reattempt"] = {"date": v["date"], "slot": slot}
                st.draft["pending"] = ["reattempt"]
                await _execute_pending(st, actor="voice")
                prompt, ended = (st.out[-1][1] if st.out else ""), True
        else:
            prompt = voice_prompt(st, step)
        if ended:
            v["status"] = "ended"
        st.counters["voice"] = v
        if st.status == "awaiting_reply":
            st.status = "in_progress"
        with session_scope() as s:
            conv = s.get(Conversation, conv_id)
            _save(s, st, conv)
            if prompt:
                s.add(Message(conversation_id=conv_id, direction="out", sender="voice", text=prompt, lang=st.lang,
                              kind="voice_prompt", billable="none"))
        return {"prompt": prompt, "ended": ended}


# --------------------------------------------------------------------------- desk actions
async def agent_send(conv_id: str, text: str, agent: str) -> dict[str, Any]:
    problems = guard.check(text)
    with session_scope() as s:
        conv = s.get(Conversation, conv_id)
        if conv.opted_out:
            return {"ok": False, "error": "Customer opted out. Messaging is blocked (Legal)."}
        if problems:
            timeline.add(s, conv.tenant_id, conv.awb, "guard_blocked", {"problems": problems, "actor": agent}, conv_id,
                         actor=agent)
            return {"ok": False, "error": "Blocked: brands do not allow refund / discount / free-delivery promises, "
                                          "and phone numbers must not be shared.", "problems": problems}
        s.add(Message(conversation_id=conv_id, direction="out", sender="agent", text=text, kind="agent",
                      billable="service", lang=conv.language))
        conv.last_outbound_at = utcnow()
        timeline.add(s, conv.tenant_id, conv.awb, "agent_message", {"agent": agent}, conv_id, actor=agent)
    return {"ok": True}


async def set_mode(conv_id: str, mode: str, agent: str) -> None:
    with session_scope() as s:
        conv = s.get(Conversation, conv_id)
        conv.mode = mode
        if mode == "human":
            conv.needs_human = False
        timeline.add(s, conv.tenant_id, conv.awb, "takeover" if mode == "human" else "handback", {"agent": agent},
                     conv_id, actor=agent)


async def agent_action(conv_id: str, action: str, params: dict[str, Any], agent: str) -> dict[str, Any]:
    """Desk-initiated write-back (same idempotent path as the bot)."""
    async with runtime.conv_lock(conv_id):
        with session_scope() as s:
            conv = s.get(Conversation, conv_id)
            ndr = s.get(Ndr, conv.ndr_pk)
            st = _load(s, conv, ndr)
        if action == "reattempt":
            dt = date.fromisoformat(params["date"])
            chk = dates.check(dt, params["slot"])
            if not chk.ok:
                return {"ok": False, "error": f"Invalid date/slot: {chk.reason}"}
            st.draft["reattempt"] = {"date": params["date"], "slot": params["slot"]}
            st.draft["pending"] = ["reattempt"]
        elif action == "address":
            if not (str(params.get("pincode", "")).isdigit() and len(str(params["pincode"])) == 6):
                return {"ok": False, "error": "Pincode must be 6 digits"}
            if not await _pincode_ok(st, str(params["pincode"])):
                return {"ok": False, "error": "Pincode not serviceable"}
            st.draft["address"] = {"line1": params["line1"], "landmark": params.get("landmark", ""),
                                   "city": params.get("city") or st.city, "pincode": str(params["pincode"])}
            st.draft["pending"] = ["address"]
        elif action == "prepaid":
            st.draft["pending"] = ["prepaid"]
        elif action == "rto":
            st.draft["rto_reason"] = params.get("reason") or "desk_decision"
            st.draft["pending"] = ["rto"]
        elif action == "opt_out":
            await _do_opt_out(st)
        else:
            return {"ok": False, "error": "unknown action"}
        if action != "opt_out":
            await _execute_pending(st, actor=f"agent:{agent}")
        with session_scope() as s:
            conv = s.get(Conversation, conv_id)
            texts = _save(s, st, conv, sender="agent")
        return {"ok": True, "messages": texts}


def is_due(dt: datetime | None, minutes: float) -> bool:
    return dt is not None and aware(dt) <= utcnow() - timedelta(minutes=minutes)
