# Revive: NDR rescue agent for Dellivery

Revive reaches every customer whose cash-on-delivery attempt failed (an NDR) on a WhatsApp-style chat, in **English, Hinglish, Hindi (Devanagari) or Tamil**. It fixes what can be fixed and writes the outcome back to the Dellivery TMS so the courier app shows it on the next run:
- a new slot
- a corrected address, with a pincode check
- a switch to prepaid
- a confirmed return

The NDR desk watches every conversation live and can take any of them over.

| | |
|---|---|
| **Live** | https://revive-419836337551.asia-south1.run.app |
| Ops console | `/ops`. The desk password is shared separately, not in the repo |
| Customer chat (simulator) | the "Open customer chat" link on any conversation, or *Simulate → Create a test NDR* |
| Test hooks | `POST /api/eval/conversations`, `POST /api/eval/conversations/{id}/messages` (enabled by `EVAL_HOOKS_ENABLED=true`) |
| API docs | `/api/docs` |

**Docs:** [Discovery note](docs/discovery.md) · [Architecture](docs/architecture.md) · [Eval report](docs/eval_report.md) · [Walkthrough prep](docs/walkthrough.md)

## Results (eval harness, `python -m evals.run_eval`)
| Set | Mode | TMS chaos | Outcome accuracy | Reply language | Double bookings | ₹ per rescued shipment |
|---|---|---|---|---|---|---|
| 300 sample conversations | LLM + rules | none | **100%** | 100% | 0 | ₹0.02 LLM · ₹0.71 incl. WhatsApp |
| 300 sample conversations | LLM + rules | 20% 500s + 30% lost write responses | **100%** | 100% | **0** (161 of 394 TMS calls failed) | ₹0.71 |
| 300 sample conversations | rules only (LLM down) | chaos | 100% | 100% | 0 | ₹0.69 |
| 51 harder hand-written cases | LLM + rules | none | 100% | 100% | 0 | ₹0.73 |

The live smoke test runs against the deployment and the **real** sandbox with a fresh key: 8 of 8 scenarios pass (`scripts/live_smoke.py`). 43 pytest tests pass.

## Try it in 2 minutes
1. Open `/ops` and sign in. The **Conversations** tab shows the live pilot feed: 2,000 sandbox NDRs are polled and contacted at a rate the TMS can take.
2. **Simulate → Create a test NDR** (pick a reason + language) → *open customer chat*. Then play the customer, for example:
   - `kal shaam aa jao`, then `haan`
   - `Address galat hai. Flat 302, Shanti Apartments, Sector 21, SBI ATM ke paas, pincode 41102`
   - `STOP`
   - `discount do toh le lunga`
3. Back in the desk, open the conversation:
   - **Timeline**: every event, including each TMS write attempt and replay
   - **TMS writes**: idempotency keys, attempts, replays
   - **LLM view**: the exact masked prompt the model saw
   - **Live TMS**: the shipment as the courier app will see it
4. **Take over** to reply as the desk. Try typing "10% off": the guard blocks it. **Desk actions** write through the same idempotent path.
5. **Simulate → Fast-forward timers** shows the no-reply path. Waiting conversations get one reminder, then an incoming **simulated voice call** in the customer chat (answer it and press keys), then a hand-off to the desk.
6. The **Metrics** tab shows contacted, resolved, rescued %, time to resolve, first-contact SLA and ₹ per rescued shipment, with the cost assumptions spelled out.

Known pilot limitation: the deployment uses SQLite on a single Cloud Run instance. A redeploy resets the history, and the poller then re-ingests and re-contacts the open NDRs. For production, set `DATABASE_URL` to Cloud SQL.

## How it works (one paragraph)
- A **poller** (the source of truth, because the webhook drops events) and a webhook fast path ingest NDRs through a **TMS client**. The client has one rate limiter per key with a priority reserve, honours `Retry-After`, backs off with jitter, and follows pagination.
- The **engine** opens with a message chosen by failure reason. It parses each reply with **rules first**, then **gpt-6-luna** on **PII-masked** text (intent JSON only, `store=false`). The rules take over automatically if the LLM fails.
- Dates are validated against TMS rules (IST, today to +3 days, no Sundays, same-day cut-off), addresses are parsed **locally**, and pincodes are checked against `/v1/pincodes`.
- Nothing is written until the bot reads the details back and gets an explicit "yes". Writes go through an **outbox** that saves the `Idempotency-Key` before the first attempt. Retries reuse the key, and if they run out the outbox reconciles against `GET /shipments`, so a lost response never double-books a courier.
- Replies are **templates** in four languages and pass an outbound guard: no refund, discount or free-delivery promises, no phone numbers.
- Silence gets **one reminder**, then a **simulated IVR call** (TTS + keypad), then hand-off to the desk. STOP opts the customer out in the TMS and locally, permanently.

## Run locally
```bash
pip install -r requirements.txt
cp .env.example .env        # set OPENAI_API_KEY (optional: rules-only works without it), OPS_PASSWORD
python -m uvicorn app.main:app --port 8080
# open http://localhost:8080/ops
```
If `TMS_API_KEY` is empty, a sandbox tenant is created on first start and its key is stored encrypted.

```bash
python -m pytest -q                                        # 43 tests
python -m evals.run_eval --mode llm                        # 300 samples, LLM cascade
python -m evals.run_eval --mode rules --chaos              # no LLM, 20% 500s + 30% lost write responses
python -m evals.run_eval --file evals/extra_conversations.jsonl
python scripts/live_smoke.py --base <deployment-url>       # grader-style test against the real sandbox
```

## Deploy (Cloud Run, asia-south1)
```powershell
python scripts/create_secrets.py <project>     # OpenAI key from .env, random app secret + desk password, pilot TMS key
powershell -File scripts/deploy.ps1 -Project <project> [-PublicUrl https://...]
```
The service runs as **one instance with CPU always on**: SQLite, in-process locks and background loops need one owner. Secrets come from Secret Manager. For production, point `DATABASE_URL` at Cloud SQL Postgres.

## Configuration
| Env | Default | Meaning |
|---|---|---|
| `OPENAI_API_KEY`, `LLM_MODEL`, `LLM_ENABLED` | –, `gpt-6-luna`, `true` | Intent parsing only. Masked prompts. |
| `TMS_BASE_URL`, `TMS_API_KEY` | sandbox, auto | Pilot feed key (eval hooks bring their own) |
| `TMS_RATE_PER_MIN`, `TMS_LOW_PRIORITY_RESERVE` | 28, 8 | Headroom under the 30/min limit, reserved for live chats |
| `EVAL_HOOKS_ENABLED` | `true` | Graders' test hooks |
| `REMINDER_AFTER_MIN`, `VOICE_AFTER_MIN`, `HANDOFF_AFTER_MIN` | 60, 30, 30 | No-reply path |
| `WA_INR_PER_TEMPLATE_MSG`, `WA_INR_PER_SERVICE_MSG`, `GST_RATE` | 0.115, 0.115, 0.18 | Cost model (Meta India rate card, Oct 2026) |
| `config/brands.json` | | Per brand: tone, allowed actions, languages (editable in the console) |

## Repo map
```
app/
  tms/client.py, ratelimit.py     TMS client: limiter, retries, pagination, idempotent writes
  services/writeback.py           outbox + reconciliation
  agent/engine.py                 conversation policy / state machine
  agent/nlu*.py, masking.py       rules + LLM cascade, PII masking
  agent/address.py, dates.py      local address parser, IST date rules
  agent/templates.py, guard.py    4-language replies, no-promise guard
  services/workers.py             poller, outreach, timers, write retrier
  api/                            eval hooks, ops console API, chat, webhook, auth
  static/                         ops console, WhatsApp-style chat, voice simulator
evals/                            harness, fake TMS (chaos), extra cases, committed reports
tests/                            pytest suite
pack/                             the pilot pack (brief, transcript, NDR events, sample conversations)
```
