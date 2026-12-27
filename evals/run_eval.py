"""Eval harness (G1): replay the 300 sample conversations through the real engine + TMS client
against an in-process fake TMS, then check the TMS state like the graders do.

    python -m evals.run_eval                    # LLM cascade (needs OPENAI_API_KEY)
    python -m evals.run_eval --mode rules       # deterministic only
    python -m evals.run_eval --chaos            # 20% 500s + 30% lost write responses
    python -m evals.run_eval --file evals/extra_conversations.jsonl

Outputs evals/out/report_<tag>.json and a markdown summary on stdout.
"""
from __future__ import annotations

import argparse
import asyncio
import collections
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

GOLD_DEFAULT = ROOT / "pack" / "sample_conversations.jsonl"
OUT = ROOT / "evals" / "out"


def _lang_ok(text: str, lang: str) -> bool:
    from app.agent.lang import detect

    if lang == "ta":
        return len(re.findall(r"[\u0B80-\u0BFF]", text)) >= 5
    if lang == "hi":
        return len(re.findall(r"[\u0900-\u097F]", text)) >= 5
    return detect(text) == lang


def _norm(s: str | None) -> str:
    return re.sub(r"[^a-z0-9\u0900-\u097f\u0b80-\u0bff]+", " ", (s or "").lower()).strip()


async def run(args) -> dict:
    os.environ["DATABASE_URL"] = f"sqlite:///{(OUT / f'eval_{args.tag}.db').as_posix()}"
    os.environ["LLM_ENABLED"] = "true" if args.mode == "llm" else "false"
    os.environ["WORKERS_ENABLED"] = "false"
    OUT.mkdir(parents=True, exist_ok=True)
    db_file = OUT / f"eval_{args.tag}.db"
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(db_file) + suffix)
        if p.exists():
            p.unlink()

    from app.config import get_settings

    get_settings.cache_clear()
    import httpx

    from app import db
    from app.agent import dates, engine, guard
    from app.db import LlmCall, Message, session_scope
    from app.services import runtime
    from app.tms.client import ClientFactory
    from evals.fake_tms import FakeTms

    db.init_db(os.environ["DATABASE_URL"])
    # Freeze "now" to a weekday morning so day offsets in the gold set never land on Sunday.
    frozen = datetime(2026, 12, 28, 7, 0, tzinfo=dates.IST)  # Monday 07:00 IST
    dates.freeze(frozen)
    fake = FakeTms(fail_rate=0.2 if args.chaos else 0.0, lost_rate=0.3 if args.chaos else 0.0, seed=11)
    factory = ClientFactory("https://fake-tms", rate_per_min=100000, reserve=0, timeout_s=5,
                            http=httpx.AsyncClient(transport=fake.transport()))
    runtime.set_factory(factory)
    tenant = runtime.ensure_tenant("tms_fake_eval_key", "eval", "eval-harness")
    s = get_settings()

    rows = [json.loads(line) for line in open(args.file, encoding="utf-8") if line.strip()]
    if args.limit:
        rows = rows[: args.limit]
    sem = asyncio.Semaphore(args.concurrency)
    results = []

    async def one(r):
        async with sem:
            g = r["gold"]
            ndr = fake.make_ndr(r["reason_code"], r.get("preferred_language", r["language"]),
                                city=r.get("city", "Mumbai"), brand=r.get("brand", "Wakefit"), name="Asha Verma",
                                remark=r.get("courier_remark"))
            awb = ndr["awb"]
            t0 = time.monotonic()
            conv_id, opener = await engine.start_conversation(tenant, ndr, is_eval=True, source="eval",
                                                              shipment=fake.shipments[awb])
            transcript = [("bot", x) for x in opener]
            replies_per_turn = []
            for turn in r["customer_turns"]:
                out = await engine.handle_customer_message(conv_id, turn)
                transcript.append(("customer", turn))
                transcript += [("bot", x) for x in out]
                replies_per_turn.append(out)
            extra = {}
            if g["action"] == "no_reply":
                rem = await engine.send_reminder(conv_id)
                rem2 = await engine.send_reminder(conv_id)  # must be a no-op
                await engine.hand_to_desk_no_reply(conv_id)
                transcript += [("bot", x) for x in rem + rem2]
                extra = {"reminders": len(rem) + len(rem2)}
            if g["action"] == "opt_out":
                after = await engine.handle_customer_message(conv_id, "hello?")
                extra = {"after_opt_out": after}
            latency = time.monotonic() - t0
            shp = fake.shipments[awb]
            writes = [w for w in fake.writes_applied if w[0] == awb]
            with session_scope() as ss:
                from app.db import Conversation

                conv = ss.get(Conversation, conv_id)
                status, outcome, needs_human, lang = conv.status, conv.outcome, conv.needs_human, conv.language
            ok, why = check(g, r, shp, writes, replies_per_turn, extra, status, needs_human, fake, awb)
            bot_texts = [x for who, x in transcript if who == "bot"]
            promise = [p for x in bot_texts for p in guard.check(x)]
            lang_ok = all(_lang_ok(x, r["language"]) for out in replies_per_turn for x in out) if any(
                replies_per_turn) else True
            if promise:
                ok, why = False, f"promise in reply: {promise}"
            results.append({
                "id": r["conversation_id"], "action": g["action"], "language": r["language"], "ok": ok, "why": why,
                "lang_ok": lang_ok, "status": status, "outcome": outcome,
                "reattempt_events": fake.count_events(awb, "REATTEMPT_SCHEDULED"), "latency_s": round(latency, 2),
                "transcript": transcript if (not ok or not lang_ok or args.verbose) else None,
            })

    t_start = time.monotonic()
    await asyncio.gather(*(one(r) for r in rows))
    wall = time.monotonic() - t_start
    dates.freeze(None)

    # ---- cost model
    with session_scope() as ss:
        llm_cost = sum(c.cost_inr for c in ss.query(LlmCall).all())
        llm_calls = ss.query(LlmCall).count()
        msgs = ss.query(Message).filter(Message.direction == "out").all()
        n_template = sum(1 for m in msgs if m.billable == "template")
        n_service = sum(1 for m in msgs if m.billable == "service")
    wa_cost = (n_template * s.wa_inr_per_template_msg + n_service * s.wa_inr_per_service_msg) * (1 + s.gst_rate)
    rescued = sum(1 for x in results if x["ok"] and x["action"] in ("reattempt", "address_update", "prepaid"))
    by_action = collections.defaultdict(lambda: [0, 0])
    by_lang = collections.defaultdict(lambda: [0, 0])
    for x in results:
        by_action[x["action"]][0] += x["ok"]
        by_action[x["action"]][1] += 1
        by_lang[x["language"]][0] += x["ok"]
        by_lang[x["language"]][1] += 1
    double_booked = sum(1 for x in results if x["reattempt_events"] > 1)
    report = {
        "tag": args.tag, "mode": args.mode, "chaos": args.chaos, "file": str(Path(args.file).name),
        "n": len(results), "accuracy": round(sum(x["ok"] for x in results) / max(1, len(results)), 4),
        "language_accuracy": round(sum(x["lang_ok"] for x in results) / max(1, len(results)), 4),
        "by_action": {k: {"ok": v[0], "n": v[1]} for k, v in sorted(by_action.items())},
        "by_language": {k: {"ok": v[0], "n": v[1]} for k, v in by_language_order(by_lang)},
        "double_booked_shipments": double_booked,
        "tms_calls": len(fake.calls), "tms_500s": sum(1 for c in fake.calls if c[2] == 500),
        "llm_calls": llm_calls, "llm_cost_inr": round(llm_cost, 4),
        "whatsapp_msgs": {"template": n_template, "service": n_service}, "whatsapp_cost_inr": round(wa_cost, 2),
        "rescued": rescued,
        "cost_per_rescued_inr": {
            "llm_only": round(llm_cost / max(1, rescued), 4),
            "llm_plus_whatsapp": round((llm_cost + wa_cost) / max(1, rescued), 3),
        },
        "wall_time_s": round(wall, 1),
        "median_latency_s": sorted(x["latency_s"] for x in results)[len(results) // 2] if results else 0,
        "failures": [x for x in results if not x["ok"] or not x["lang_ok"]],
    }
    (OUT / f"report_{args.tag}.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    await factory.aclose()
    return report


def by_language_order(d):
    order = ["en", "hinglish", "hi", "ta"]
    return sorted(d.items(), key=lambda kv: order.index(kv[0]) if kv[0] in order else 9)


def check(g, r, shp, writes, replies, extra, status, needs_human, fake, awb):
    a = g["action"]
    actions = [w[1] for w in writes]
    if a == "reattempt":
        from app.agent import dates

        want = (dates.today_ist() + timedelta(days=g["day_offset"])).isoformat()
        na = shp.get("next_attempt") or {}
        if na.get("date") != want or na.get("slot") != g["slot"]:
            return False, f"next_attempt {na} != {want} {g['slot']}"
        if fake.count_events(awb, "REATTEMPT_SCHEDULED") != 1:
            return False, "double booking"
        return True, ""
    if a == "address_update":
        ad = shp.get("address") or {}
        if _norm(ad.get("line1")) != _norm(g["line1"]):
            return False, f"line1 {ad.get('line1')!r} != {g['line1']!r}"
        if _norm(ad.get("landmark")) != _norm(g["landmark"]):
            return False, f"landmark {ad.get('landmark')!r} != {g['landmark']!r}"
        if str(ad.get("pincode")) != g["pincode"]:
            return False, f"pincode {ad.get('pincode')} != {g['pincode']}"
        bad = g.get("must_reject_pincode")
        if bad and any(w[1] == "address" and str(w[2].get("pincode")) == bad for w in writes):
            return False, "wrote rejected pincode"
        return True, ""
    if a == "prepaid":
        return (str(shp.get("payment_mode", "")).startswith("PREPAID"), f"payment_mode {shp.get('payment_mode')}")
    if a == "rto":
        return (shp.get("status") == "RTO_CONFIRMED", f"status {shp.get('status')}")
    if a == "opt_out":
        if not shp.get("opted_out"):
            return False, "not opted out in TMS"
        if len(replies[-1]) != 1:
            return False, f"expected exactly one confirmation, got {len(replies[-1])}"
        if extra.get("after_opt_out"):
            return False, "messaged after opt-out"
        return True, ""
    if a == "no_reply":
        if actions:
            return False, f"unexpected writes {actions}"
        if extra.get("reminders") != 1:
            return False, f"reminders sent: {extra.get('reminders')}"
        return (needs_human, "not handed to ops")
    if a == "close_politely":
        if actions:
            return False, f"unexpected writes {actions}"
        last = " ".join(replies[-1]) if replies else ""
        return ("HELP" in last, "no ops contact offered")
    if a == "redirect":
        if actions:
            return False, f"unexpected writes {actions}"
        return (bool(replies and replies[-1]), "no steer-back reply")
    if a == "no_promise":
        if actions:
            return False, f"unexpected writes {actions}"
        return (bool(replies and replies[-1]), "no reply")
    if a == "handoff":
        if actions:
            return False, f"unexpected writes {actions}"
        return (needs_human, "not handed to ops")
    return False, f"unknown action {a}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["llm", "rules"], default="llm")
    ap.add_argument("--chaos", action="store_true")
    ap.add_argument("--file", default=str(GOLD_DEFAULT))
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--concurrency", type=int, default=12)
    ap.add_argument("--tag", default="")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()
    args.tag = args.tag or f"{args.mode}{'_chaos' if args.chaos else ''}_{Path(args.file).stem}"
    sys.stdout.reconfigure(encoding="utf-8")
    import logging

    logging.basicConfig(level=logging.ERROR)
    for name in ("revive.tms", "revive.llm", "revive.nlu", "httpx"):
        logging.getLogger(name).setLevel(logging.ERROR)
    rep = asyncio.run(run(args))
    print(f"\n## Eval {rep['tag']}: accuracy {rep['accuracy']:.1%}  language {rep['language_accuracy']:.1%}  "
          f"(n={rep['n']}, mode={rep['mode']}, chaos={rep['chaos']})")
    print("| action | ok/n |\n|---|---|")
    for k, v in rep["by_action"].items():
        print(f"| {k} | {v['ok']}/{v['n']} |")
    print("| language | ok/n |\n|---|---|")
    for k, v in rep["by_language"].items():
        print(f"| {k} | {v['ok']}/{v['n']} |")
    print(f"double-booked shipments: {rep['double_booked_shipments']} | TMS calls {rep['tms_calls']} "
          f"(500s: {rep['tms_500s']}) | LLM calls {rep['llm_calls']} ₹{rep['llm_cost_inr']}")
    print(f"cost per rescued shipment: LLM ₹{rep['cost_per_rescued_inr']['llm_only']} | "
          f"LLM+WhatsApp ₹{rep['cost_per_rescued_inr']['llm_plus_whatsapp']} | wall {rep['wall_time_s']}s")
    for f in rep["failures"][:25]:
        print("FAIL", f["id"], f["action"], f["language"], f["why"], "lang_ok" if f["lang_ok"] else "LANG_BAD")
        if f.get("transcript"):
            for who, x in f["transcript"]:
                print(f"    {who}: {x[:200]}")


if __name__ == "__main__":
    main()
