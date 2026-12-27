# Walkthrough prep

## 1. Role-play: explaining a wrong reschedule to Ritu (Ops head)

**Scenario:** a customer in Lucknow wrote *"kal phone band tha, parso shaam aana"*. The bot booked **tomorrow** evening. The courier went, the customer wasn't home, and Ritu is upset.

**Me:** "Ritu, yesterday we booked AWB …4821 for the wrong day. The customer asked for the day after tomorrow and we booked tomorrow. The courier made a wasted trip and the customer got a second failed attempt. That's on us, and here is exactly what happened."

**What happened (from the shipment timeline in the console):**
1. 18:02, customer message. The parser found two day words: *kal* (yesterday, in "kal phone band tha") and *parso* (the request).
2. Our rule for messages with several day words was wrong for this sentence shape, so the read-back said "Monday evening".
3. The customer replied "haan" to the read-back without reading it closely. We wrote the booking with an idempotency key, so there was one booking, not two.

**What I've already done:**
- Rebooked the correct day through the console (the timeline shows one change, made by me) and messaged the customer an apology.
- Searched every booking from the last 7 days where the message had more than one day word and the booked offset differed from the last one. That found 3 more. Two had already been delivered and one I rebooked.

**What changes so it doesn't happen again:**
- *(built)* The case is in the eval set (`extra_conversations.jsonl`, *"Kal nahi ho payega, parso shaam ko aana"*). It runs on every change.
- *(built)* When the rules and the LLM read a different day, the parse is flagged `day_disagreement` in the shipment timeline (the `nlu_parsed` event), so the desk can filter and review those bookings before the courier's run is planned.
- *(proposed, ~1 hour)* When a message has more than one day word, the read-back quotes the customer's own words ("You said *parso shaam*, which is Wednesday 30 Dec evening, correct?").

**What I'm not going to say:** "the AI did it". The bot only books after a read-back and an explicit yes. Our read-back wasn't clear enough, and we've fixed that.

**What Ritu gets:** the incident count (4 out of ~N bookings this week), the fix, and the new metric on her screen: wrong-day rebooks per 1,000 bookings.

## 2. Scoping trade-offs I made
| Chose | Over | Because |
|---|---|---|
| Templated replies + LLM only for parsing | LLM-generated replies | Brands are touchy about promises, and Legal wants reviewable text. Templates in 4 languages took half a day and remove a whole class of risk. |
| Read-back before *every* write | Writing straight away on a confident parse | One extra customer turn costs less than a courier penalty for a wrong booking. The gold set confirms on every outcome. |
| A simulated channel (web chat + IVR) | A WhatsApp Business / Twilio integration | Meta template approval doesn't fit in 5 days. The channel is behind one interface, and the engine and write-back are the hard parts. |
| SQLite + a single instance | Cloud SQL + a queue | Pilot scale (a few thousand NDRs a day) fits easily. `DATABASE_URL` is the migration path. I'd move in week 2 if the pilot continues. |
| Polling as the source of truth | Relying on the webhook | Karan said the webhook drops events. Polling uses at most ~20 of the 30 req/min. The webhook only makes things faster. |
| Local address parsing | Asking the LLM for line1 / landmark | "No addresses in AI logs" covers the customer's own message. The parser gets 55/55 on the gold set and is backed by LLM role labels. |
| Per-AWB suppression for sandbox/eval NDRs | Per-phone everywhere | Every sandbox NDR shares one phone number. Per-phone would silence every later test. Real NDRs use per-phone suppression. |
| One reminder, then a voice call, then the desk | Several reminders | Ritu: "one reminder, we don't spam". The voice call is a different channel, and Ops can turn it off (`VOICE_ENABLED`). |

## 3. What I'd measure in week 1 of a real rollout
**Daily, on Ritu's screen:**
1. **Time to first contact** (p50/p95 from `attempted_at`) and the % within 30 minutes. If this slips, the poller or rate budget is the bottleneck.
2. **Reply rate by language and city.** This checks the opener-language guess (31% of NDRs have no `preferred_language`).
3. **Outcome mix by reason:** rescued %, RTO %, opted out %, handed to desk %.
4. **Re-attempt success** (delivered on the booked attempt). This is the metric that actually moves RTO. A low rate on one slot or city means courier capacity, not the bot.
5. **Cost per rescued shipment**, split into LLM, WhatsApp and voice. Expected ≈ ₹1–3, well under ₹10.

**Safety and quality (zero-tolerance; any non-zero value is reviewed the same day):**
- double bookings (count of `REATTEMPT_SCHEDULED` > 1 per attempt cycle)
- messages sent after STOP
- promise-guard blocks (bot = bug, desk = coaching)
- address writes with a pincode the customer later disputes

**Model health:**
- rules-vs-LLM disagreement rate
- LLM fallback rate
- % of conversations that hit "didn't understand" twice
- A weekly sample of 50 transcripts reviewed with Fatima's team, with new edge cases added to the eval set

**Business, with a control group:** RTO rate on pilot brands vs. a matched control (same brands, a random 20% of NDRs held out to the current desk process). Without a holdout we can't prove the 31% → 24% claim.
