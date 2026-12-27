# Discovery note: Dellivery NDR rescue pilot

*FDE placement, day 1. Sources: client brief, kick-off call (Ritu, Ops head; Karan, TMS; Fatima, NDR desk lead), 2,000 seeded NDR events, 300 sample conversations, and live probing of the TMS sandbox.*

## Users
| Who | What they need from the pilot |
|---|---|
| **NDR customers** (COD buyers, mostly tier-1/2 cities) | Fix a failed delivery in a short chat, in their own language: Hinglish in Roman script in the north, Hindi script for older UP/Bihar customers, Tamil in Tamil Nadu, English elsewhere. No spam, an easy STOP. |
| **NDR desk** (40 agents, Gurugram; lead Fatima) | One screen with every conversation, the ability to take over, and only the cases that really need a human. |
| **Ops head** (Ritu) | Rescued shipments, the RTO trend, and cost per rescued shipment (finance needs a story above ₹10). |
| **Couriers** (indirect) | A correct next attempt in the courier app. Never the same shipment twice in one run (they get penalised). |
| **TMS team** (Karan) | A client that doesn't overload a legacy API: 30 req/min/key, random 500s, a webhook that drops events. |
| **Legal / brands** | No customer phone numbers or addresses in third-party AI logs. STOP is honoured permanently. No refund, discount or free-delivery promises. |

## Today's process
COD first-attempt failure rate is about 18%. The TMS raises an NDR → it lands in a spreadsheet → desk agents phone customers. They reach about 35%, often *after* the courier has already marked the shipment RTO. Each RTO costs the brand ₹150–200 in two-way freight. Pilot brands run at a 31% RTO rate, and brands are leaving because of it. There is no record per shipment of who said what, and no measurement of cost or time to resolve.

What the data says (2,000 seeded NDRs):
- Reasons: not reachable 38%, address issue 23%, future delivery 14%, refused 13%, COD not ready 12%.
- Address issues split evenly into "pincode mismatch", "house number missing" and "landmark needed".
- Refusals split into "refused at door" and "says not ordered".
- `preferred_language` is missing for 31% of NDRs, and where present it is set per city (a "Karthik Pillai" in Mumbai is tagged `hi`). So the opener uses a best guess, and every reply after that follows the language the customer actually writes in.
- In the sample conversations, 11 of 55 address fixes start with a 5-digit (invalid) pincode, and every successful outcome is confirmed with a read-back ("Haan sahi hai").

What the sandbox showed (probed on day 1):
- Rate limit: the 429 arrives on the 31st request within a minute, with `Retry-After: 21`.
- About 6% of reads return 500.
- **Without an `Idempotency-Key`, a repeated re-attempt POST creates a second `REATTEMPT_SCHEDULED` event.**
- The TMS accepts a re-attempt on a shipment that is already `RTO_CONFIRMED`, so state guarding must live on our side.
- Date errors are `SUNDAY` / `BAD_DATE` (window is today to +3 days, IST) / `BAD_SLOT`. Pincode errors are `BAD_PINCODE` / `NOT_SERVICEABLE`.

## Success metrics
| Metric | Baseline | Pilot target (4 weeks) | How we measure |
|---|---|---|---|
| RTO rate, pilot brands | 31% | **< 24%** | TMS final status per pilot AWB vs. a matched control cohort |
| Re-attempt success | n/a | **> 70%** | Delivered on the booked attempt ÷ re-attempts booked by Revive (TMS timeline) |
| Median time to resolve | days (manual) | **< 2 h** | First message → confirmed write-back (console metric) |
| First contact within 30 min of the failed attempt | ~0% | ≥ 95% | NDR `attempted_at` → first message (live feed only, excluding backlog) |
| Reach (customer replied) | 35% (calls) | ≥ 50% | Replied ÷ contacted |
| Cost per rescued shipment | n/a | **< ₹10** | (LLM tokens + WhatsApp messages + voice) ÷ rescued. Currently ≈ ₹0.7 in the eval and ₹2–3 in live demos |
| Safety | n/a | 0 incidents | Promises blocked by the guard, messages sent after STOP, double bookings (all logged) |

## Scope (pilot)
- Ingest NDRs by polling, with the webhook as a fast path. Contact every open NDR within 30 minutes, on a WhatsApp-style chat, in en / Hinglish / hi / ta.
- Fix four things and write them back idempotently:
  - new slot: today to +3 days, no Sundays, morning / afternoon / evening
  - corrected address: house number + landmark + pincode, with the pincode checked against the TMS before writing
  - switch to prepaid: the TMS sends the payment link
  - RTO when the customer insists
- Read back and confirm before every write. Send one reminder on silence, then a simulated IVR call, then hand to the desk.
- STOP → opt-out endpoint, plus local suppression, never message again. Abuse → close politely and offer HELP, no write. Discount or refund asks → a fixed "can't change the price" reply. Off-topic → steer back to the delivery.
- Ops console: live list with filters, transcript, per-shipment timeline, human takeover, desk actions through the same idempotent path, metrics and cost.
- Per-brand config (tone, allowed actions, languages). Eval harness on the 300 samples plus 51 harder hand-written cases.

## Non-scope (and why)
- **Real WhatsApp Business API / templates.** Needs Meta approval of the business and templates, which isn't possible in 5 days. The channel is behind one interface, so the web simulator can be swapped out.
- **Real outbound voice.** The IVR is simulated (TTS + keypad) and reuses the same write path.
- **Promises of any kind** (refund, discount, free delivery, exact delivery times). The bot can't make them and neither can desk agents (the guard blocks them).
- **Payment collection or reconciliation** (the TMS owns the payment link). Courier routing. Multi-attempt policy beyond +3 days.
- **Brand-specific return policies.** "Not ordered" is handled as a gentle check, then RTO if the customer insists (Ritu: "don't fight").

## Risks and mitigations
| Risk | Mitigation in the build |
|---|---|
| Double-booking a courier (retry after a lost response) | Idempotency key saved before the first attempt and reused on every retry. Dedupe on (AWB, action, payload). If retries run out, reconcile against `GET /shipments`. Tested with 30% lost responses + 20% 500s: 0 double bookings in 300 conversations. |
| TMS overload / 429 storms | One sliding-window limiter per key (28/min). Low-priority callers (poller, outreach) can't spend the last 8 tokens. `Retry-After` pauses everyone on that key. Exponential backoff with jitter. |
| PII leaking to the LLM | The LLM only classifies intent. Addresses are parsed locally. The prompt is masked (phones, emails, names, address fragments, 3+ digit numbers), checked for leaks before sending, and sent with `store=false`. Logs are scrubbed too. The console shows exactly what the LLM saw. |
| Wrong understanding → wrong write | Every write needs an explicit read-back "yes". Dates are validated against TMS rules before the read-back. Rules and the LLM cross-check each other. |
| Messaging someone who opted out | Opt-out is checked before every outbound message, plus the TMS `opted_out` flag. Suppression is by phone number for real NDRs. Eval and synthetic NDRs suppress by AWB, because all sandbox-generated NDRs share one placeholder phone. |
| LLM outage or latency | The rules engine handles 100% of the sample set alone, so the bot falls back to it automatically. |
| Single-instance SQLite on Cloud Run | Fine for a pilot. `DATABASE_URL` swaps to Cloud SQL Postgres without code changes. |
