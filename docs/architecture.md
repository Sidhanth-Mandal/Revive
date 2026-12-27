# Architecture

```
               ┌──────────── TMS sandbox (30 req/min/key, random 500s, lost write responses) ────────────┐
               │  GET /v1/ndr (paginated)   GET /v1/shipments/{awb}   GET /v1/pincodes/{pin}             │
               │  POST reattempt | address | payment-mode | rto | opt-out   (Idempotency-Key)            │
               └──────▲──────────────────────────────▲───────────────────────────────▲─────────────────────┘
                      │ poll (low priority)          │ writes (high priority)        │ webhook ndr.created
                      │                              │                               │ (hint only)
┌─────────────────────┴──────────────────────────────┴───────────────────────────────┴─────────────────────┐
│ Revive (FastAPI, one Cloud Run instance)                                                                 │
│                                                                                                          │
│  TmsClient ── per-key sliding-window limiter + priority reserve + Retry-After + backoff/jitter           │
│     ▲                                                                                                    │
│  Writeback outbox ── key persisted BEFORE attempt → retry same key → reconcile via GET → background retry│
│     ▲                                                                                                    │
│  Engine (deterministic policy / state machine)                                                           │
│     ├─ NLU cascade: rules (fast path + fallback) ─▶ masked text ─▶ gpt-6-luna (intent JSON only)         │
│     ├─ local address parser (never leaves the process)                                                   │
│     ├─ IST date rules (today..+3, no Sunday, same-day cut-off) + pincode check                          │
│     ├─ templated replies in en / Hinglish / हिन्दी / தமிழ் + outbound guard (no promises, no phones)      │
│     └─ timers: one reminder → simulated IVR call → hand-off to desk                                      │
│                                                                                                          │
│  Channels: customer web chat (WhatsApp-style simulator) · eval hooks (/api/eval/…) · voice simulator     │
│  Ops console: list + filters, transcript, timeline, takeover, desk actions, metrics, cost, brand config  │
│  SQLite (WAL): ndrs, conversations, messages, events (timeline), tms_writes (outbox), llm_calls, opt_outs│
└──────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

## Key decisions

| Decision | Why | Trade-off |
|---|---|---|
| **The LLM parses; code decides.** gpt-6-luna returns `{intent, language, day_offset, slot, abusive, address_roles}`. Replies are templates. | Legal and brand safety: nothing the model writes reaches a customer, and nothing it says triggers a write without a deterministic read-back + "yes". | Replies are less "chatty". In return Ops and Legal can review every sentence. |
| **Rules first, LLM second, rules as fallback.** | Exact STOP or a plain "yes" while confirming needs no model call (lower latency and cost). If the LLM fails, the bot keeps working (rules alone pass 351/351 of our eval cases). | Two parsers to maintain. The eval harness keeps them honest. |
| **Address parsing is local.** The LLM sees `Flat [A1], [A2] Apartments, near [A3], pincode [PIN1]`. | "No addresses in third-party AI logs" applies even to the address the customer types. | The parser is heuristic. The LLM's role labels fill gaps. |
| **Outbox with persisted idempotency keys.** | The graders' TMS loses responses to successful writes. Same key on retry → replay, not a second booking. Reconcile with `GET` when retries run out. | One extra table and a background retrier. |
| **Per-key limiter with a reserve.** | Polling 2,000 NDRs (40 pages) must not starve a customer waiting on a booking. | Backlog outreach is slower (~20 per minute). |
| **Single Cloud Run instance + SQLite.** | Simple, cheap, in-process locks are enough for a pilot, and the background loops need one owner. | Restarts lose state. Production: Cloud SQL (`DATABASE_URL`), Cloud Tasks for timers, more than one instance. |
| **Opt-out scope.** By phone hash for real NDRs. By AWB for eval and synthetic NDRs. | Every sandbox-generated NDR shares the phone `9167021521`. Suppressing by phone would silence every later test. | Documented. Real traffic gets the stricter rule. |

## Conversation policy (summary)

| Customer says | Bot does | TMS |
|---|---|---|
| a day and/or slot | validates (window, Sunday, same-day cut-off), asks for the missing piece, reads back | `reattempt` after "yes" |
| address details | parses locally, rejects a 5-digit pincode, checks serviceability, asks for any missing house number / landmark, reads back, then asks for a slot | `address` after "yes" |
| pay online / UPI / link | offers to switch, reads back the amount, sends the link from the TMS response, then asks for a slot | `payment-mode` after "yes" |
| not ordered / don't want | one gentle check ("someone at home may have ordered"), then RTO if they insist | `rto` after "yes" |
| STOP / unsubscribe / message mat bhejo | confirms once, then silence forever (including reminders and voice) | `opt-out` |
| abuse | apologises, stops, offers HELP | none |
| discount / refund / free delivery | "can't change the price", offers re-delivery or return | none |
| off-topic | "only help with your delivery" + reason-specific steer | none |
| silence | one reminder → simulated IVR call → desk hand-off | none |
| "talk to a person" / HELP | flags for the desk | none |

## PII handling
- **Stored:** the phone number is Fernet-encrypted at rest and shown masked in the console. "Reveal" is logged in the timeline. API keys for eval tenants are encrypted.
- **LLM:** masked text only, leak check before sending, `store=false`. The console's "LLM view" shows the exact prompt.
- **Logs:** a filter scrubs phone numbers, pincodes and API keys from every log line, including uvicorn access logs.
- **Customer chat links** use unguessable tokens. The desk console sits behind a password and a signed HttpOnly cookie. Security headers include a strict CSP. All UI rendering uses `textContent`.
