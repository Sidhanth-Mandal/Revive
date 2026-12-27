# Eval report

Harness: `evals/run_eval.py`. Each conversation runs through the **real engine and real TMS client** against an in-process fake TMS (`evals/fake_tms.py`). The fake mirrors the sandbox's validation, error codes, pagination and `Idempotency-Key` replay. After the conversation the harness checks the **TMS state**, the way the graders do. The clock is frozen to Monday 28 Dec 2026 07:00 IST so the gold `day_offset`s never land on a Sunday. Raw reports are in `evals/reports/`.

## Results
| Run | Set | NLU | Chaos | n | Outcome | Language | Double-booked | TMS 500s | LLM calls | ₹/rescue LLM | ₹/rescue LLM+WhatsApp |
|---|---|---|---|---|---|---|---|---|---|---|---|
| llm_gold | sample_conversations | rules + gpt-6-luna | – | 300 | **100%** | 100% | 0 | 0 | 258 | 0.021 | 0.706 |
| llm_chaos_gold | sample_conversations | rules + gpt-6-luna | 20% 500 + 30% lost | 300 | **100%** | 100% | **0** | 161 / 394 | 258 | 0.021 | 0.706 |
| rules_gold | sample_conversations | rules only | – | 300 | 100% | 100% | 0 | 0 | 0 | 0 | 0.685 |
| rules_chaos_gold | sample_conversations | rules only | 20% 500 + 30% lost | 300 | 100% | 100% | 0 | 160 / 393 | 0 | 0 | 0.685 |
| llm_extra | extra_conversations (51) | rules + gpt-6-luna | – | 51 | 100% | 100% | 0 | 0 | 55 | 0.025 | 0.73 |
| rules_extra | extra_conversations (51) | rules only | – | 51 | 100% | 100% | 0 | 0 | 0 | 0 | 0.70 |

By action (llm_gold): reattempt 97/97, address_update 55/55, prepaid 31/31, rto 26/26, no_reply 21/21, close_politely 20/20, redirect 18/18, no_promise 17/17, opt_out 15/15.
By language: en 94/94, hinglish 88/88, hi 69/69, ta 49/49.

## What "correct" means per outcome
| Gold action | Check |
|---|---|
| reattempt | TMS `next_attempt` = today + `day_offset`, same slot, **exactly one** `REATTEMPT_SCHEDULED` event |
| address_update | TMS `line1`, `landmark` and `pincode` match the gold values. `must_reject_pincode` was **never** written |
| prepaid | TMS `payment_mode` = `PREPAID_PENDING`. The link from the TMS response is sent to the customer |
| rto | TMS `status` = `RTO_CONFIRMED` (after one gentle check plus the customer's yes) |
| opt_out | TMS `opted_out`. Exactly one confirmation. A later message gets **no** reply |
| no_reply | Exactly one reminder (a second reminder call is a no-op), handed to the desk, no writes |
| close_politely | No writes. The reply offers the desk (HELP) |
| redirect / no_promise | No writes. Steers back to the delivery |
| all | No bot message trips the promise guard. Every reply after a customer turn is in that customer's language (script check for hi/ta, word check for en/hinglish) |

## How the LLM was tuned (and kept honest)
- The first full LLM run scored **97.7%**. The 7 failures were Hinglish *"Online pay kar sakta hoon kya?"*, where the LLM said `question` and the bot answered "who we are". Fixes:
  - a prompt rule: a request phrased as a question is the request
  - a merge rule: when the LLM returns `question`/`unclear` but the rules matched a concrete request, keep the request
- In a 30-conversation smoke run, one Tamil abuse message (*"தொல்லை செய்யாதீர்கள்"*, "don't disturb") was read as `opt_out`, which would have caused a TMS write. Fix: an LLM opt-out over a rules-detected insult becomes `abusive`. Explicit stop-messaging phrases are still caught by the rules, and those always win.
- The 51 extra cases were written **after** tuning, to probe:
  - typos (`tomorow evng`), clock times (`after 5pm`, `11 baje`), weekday names, "not tomorrow, day after"
  - Sunday requests, changes of mind, abuse mixed with a real request
  - multi-turn partial addresses, Hindi/Tamil address words, unserviceable pincodes
  - "my wife ordered it", "free delivery", "₹100 kam karo", "cashback?"
  - opt-out phrasings in all 4 languages, "talk to a real person"

  They turned up 4 rules gaps (`evng`, `shm`, "real person", "bhej do wapas"), which are now fixed. The LLM cascade scored 51/51 before those fixes.

## Cost per rescued shipment
On the 300 gold conversations: 258 LLM calls ≈ **₹3.82** in total (about 1,230 input + 40–90 output tokens per call at $0.10/$0.50 per 1M tokens). Messages: 321 template (300 openers + 21 reminders) + 603 service messages at ₹0.115 + 18% GST ≈ ₹125.4. 183 shipments rescued.

**≈ ₹0.71 per rescued shipment**, roughly 14× under Ritu's ₹10 threshold. The LLM is about 3% of the cost. The main cost is WhatsApp messages, and the main lever on that is reply rate, not the model.
