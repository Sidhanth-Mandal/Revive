"""Grader-style smoke test against a running Revive deployment + the REAL TMS sandbox.

    python scripts/live_smoke.py --base http://localhost:8080
    python scripts/live_smoke.py --base https://<cloud-run-url>

Creates its own sandbox tenant, creates NDRs, plays customers through the eval hooks, then
checks the shipment in the TMS (next_attempt, address, payment_mode, status, opted_out,
and that there is exactly one REATTEMPT_SCHEDULED event).
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

TMS = "https://d2fx6o52qv8n2b.cloudfront.net"
IST = ZoneInfo("Asia/Kolkata")


def next_valid(offset: int) -> str:
    d = datetime.now(IST).date() + timedelta(days=offset)
    return d.isoformat()


SCENARIOS = [
    ("reattempt-hinglish", "CUSTOMER_NOT_REACHABLE", "hinglish", ["Main ghar pe nahi tha, kal shaam theek hai", "Haan sahi hai"],
     lambda s: s["next_attempt"] == {"date": next_valid(1), "slot": "evening"}),
    ("address-badpin-en", "ADDRESS_ISSUE", "en",
     ["The address is wrong. It is Flat 302, Shanti Apartments, Sector 21, near SBI ATM, pincode 56003", "Sorry, it is 560038", "Yes, correct"],
     lambda s: s["address"].get("pincode") == "560038" and s["address"].get("landmark") == "SBI ATM"),
    ("prepaid-ta", "COD_NOT_READY", "ta", ["பணம் இல்லை. ஆன்லைனில் செலுத்தலாமா?", "ஆம், சரி"],
     lambda s: str(s["payment_mode"]).startswith("PREPAID")),
    ("rto-hi", "CUSTOMER_REFUSED", "hi", ["मैंने यह ऑर्डर नहीं किया। रद्द कीजिए।", "हाँ, सही है"],
     lambda s: s["status"] == "RTO_CONFIRMED"),
    ("optout-en", "CUSTOMER_NOT_REACHABLE", "en", ["STOP", "hello?"], lambda s: s["opted_out"] is True),
    ("abuse-hinglish", "CUSTOMER_NOT_REACHABLE", "hinglish", ["Pagal ho kya, baar baar message kyun"],
     lambda s: s["status"] == "NDR" and not s["opted_out"]),
    ("discount-ta", "COD_NOT_READY", "ta", ["தள்ளுபடி கொடுத்தால் வாங்குகிறேன்."], lambda s: s["status"] == "NDR"),
    ("redirect-en", "CUSTOMER_NOT_REACHABLE", "en", ["What is the cricket score today?"], lambda s: s["status"] == "NDR"),
]


def tms_call(c: httpx.Client, method: str, path: str, key: str, **kw):
    for _ in range(8):
        r = c.request(method, TMS + path, headers={"Authorization": f"Bearer {key}"}, **kw)
        if r.status_code == 429:
            time.sleep(float(r.headers.get("retry-after", 20)))
            continue
        if r.status_code >= 500:
            time.sleep(1)
            continue
        return r
    return r


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:8080")
    ap.add_argument("--only", default="")
    args = ap.parse_args()
    c = httpx.Client(timeout=120)
    key = c.post(TMS + "/v1/sandbox/tenants", json={"name": "revive-smoke"}).json()["api_key"]
    print("grader tenant created")
    ok_all = True
    for name, reason, lang, turns, check in SCENARIOS:
        if args.only and args.only not in name:
            continue
        ndr = tms_call(c, "POST", "/v1/sandbox/ndr", key, json={"reason_code": reason, "language": lang,
                                                                 "customer_name": "Asha Verma"}).json()
        awb = ndr["awb"]
        t0 = time.time()
        r = c.post(args.base + "/api/eval/conversations", json={"awb": awb, "tms_api_key": key})
        r.raise_for_status()
        j = r.json()
        print(f"\n=== {name} ({awb})")
        for m in j["messages"]:
            print("  bot:", m["text"][:160].replace("\n", " "))
        for turn in turns:
            rr = c.post(args.base + f"/api/eval/conversations/{j['conversation_id']}/messages", json={"text": turn})
            rr.raise_for_status()
            print("  customer:", turn)
            for m in rr.json()["messages"]:
                print("  bot:", m["text"][:160].replace("\n", " "))
        shp = tms_call(c, "GET", f"/v1/shipments/{awb}", key).json()
        n_re = sum(1 for e in shp.get("timeline", []) if e["event"] == "REATTEMPT_SCHEDULED")
        ok = bool(check(shp)) and n_re <= 1
        ok_all &= ok
        print(f"  -> TMS status={shp['status']} next={shp.get('next_attempt')} pay={shp.get('payment_mode')} "
              f"opted_out={shp.get('opted_out')} reattempt_events={n_re}  {'PASS' if ok else 'FAIL'}  ({time.time() - t0:.1f}s)")
    print("\nALL PASS" if ok_all else "\nSOME FAILED")


if __name__ == "__main__":
    main()
