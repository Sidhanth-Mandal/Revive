"""In-process fake of the Dellivery TMS sandbox (httpx.MockTransport).

Mirrors what we observed on the real sandbox (error codes, validation, Idempotency-Key replay,
pagination, 30/min limit) and adds chaos knobs:
  fail_rate  - 500 returned BEFORE the write is applied
  lost_rate  - write applied, then 500 returned (the "lost response" case from the brief)
"""
from __future__ import annotations

import json
import random
import time
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx

IST = ZoneInfo("Asia/Kolkata")


class FakeTms:
    def __init__(self, fail_rate: float = 0.0, lost_rate: float = 0.0, rate_limit: int | None = None,
                 seed: int = 7, today: date | None = None):
        self.fail_rate = fail_rate
        self.lost_rate = lost_rate
        self.rate_limit = rate_limit
        self.rng = random.Random(seed)
        self.today = today
        self.ndrs: dict[str, dict[str, Any]] = {}  # awb -> ndr
        self.shipments: dict[str, dict[str, Any]] = {}
        self.idem: dict[tuple[str, str], tuple[int, dict]] = {}
        self.calls: list[tuple[str, str, int]] = []
        self._stamps: dict[str, list[float]] = {}
        self.writes_applied: list[tuple[str, str, dict]] = []
        self._seq = 0

    # ------------------------------------------------------------ helpers
    def _today(self) -> date:
        if self.today:
            return self.today
        from app.agent import dates

        return dates.today_ist()

    def add_ndr(self, ndr: dict[str, Any]) -> dict[str, Any]:
        awb = ndr["awb"]
        self.ndrs[awb] = dict(ndr, status="open")
        self.shipments[awb] = {
            "awb": awb, "brand": ndr.get("brand"), "status": "NDR", "payment_mode": ndr.get("payment_mode", "COD"),
            "cod_amount": ndr.get("cod_amount"), "address": dict(ndr.get("address") or {}), "next_attempt": None,
            "opted_out": False, "payment_link": None,
            "timeline": [{"at": ndr.get("attempted_at"), "event": "DELIVERY_FAILED", "detail": ndr.get("reason_code")}],
        }
        return self.ndrs[awb]

    def make_ndr(self, reason_code: str, language: str | None, city: str = "Mumbai", brand: str = "Wakefit",
                 name: str = "Test Customer", pincode: str | None = None, remark: str | None = None) -> dict:
        self._seq += 1
        pins = {"Mumbai": "400013", "Delhi": "110033", "Bengaluru": "560076", "Pune": "411001", "Lucknow": "226001",
                "Chennai": "600002", "Coimbatore": "641001", "Hyderabad": "500001", "Patna": "800001",
                "Jaipur": "302001"}
        remarks = {"CUSTOMER_NOT_REACHABLE": "Phone switched off, no answer at door",
                   "FUTURE_DELIVERY_REQUESTED": "Customer asked to come later",
                   "COD_NOT_READY": "Customer did not have cash", "ADDRESS_ISSUE": "Address incomplete, house number missing",
                   "CUSTOMER_REFUSED": "Refused at door"}
        ndr = {
            "ndr_id": f"NDRFAKE{self._seq:05d}", "awb": f"DLVFAKE{100000 + self._seq}", "brand": brand,
            "reason_code": reason_code, "courier_remark": remark or remarks.get(reason_code, ""), "attempt_no": 1,
            "attempted_at": (datetime.now(IST) - timedelta(minutes=10)).isoformat(), "payment_mode": "COD",
            "cod_amount": 749, "customer": {"name": name, "phone": f"98{self._seq:08d}", "preferred_language": language},
            "address": {"line1": "108, Civil Lines", "city": city, "pincode": pincode or pins.get(city, "400013")},
            "items": [{"sku": "SKU1", "name": "Kurta", "qty": 1}],
        }
        return self.add_ndr(ndr)

    def count_events(self, awb: str, event: str) -> int:
        return sum(1 for e in self.shipments[awb]["timeline"] if e["event"] == event)

    def _resp(self, status: int, body: Any, headers: dict[str, str] | None = None) -> httpx.Response:
        return httpx.Response(status, content=json.dumps(body).encode(), headers={"content-type": "application/json",
                                                                                  **(headers or {})})

    def _err(self, status: int, code: str, msg: str) -> httpx.Response:
        return self._resp(status, {"error": {"code": code, "message": msg}})

    # ------------------------------------------------------------ handler
    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        method = request.method
        key = (request.headers.get("authorization") or "").replace("Bearer ", "")
        if path == "/v1/sandbox/tenants" and method == "POST":
            return self._resp(201, {"tenant_id": "tfake", "api_key": f"tms_fake{self.rng.randrange(10**8)}",
                                    "ndr_events": len(self.ndrs)})
        if self.rate_limit:
            now = time.monotonic()
            st = [x for x in self._stamps.get(key, []) if now - x < 60]
            if len(st) >= self.rate_limit:
                self.calls.append((method, path, 429))
                return self._resp(429, {"error": {"code": "RATE_LIMITED", "message": "Too many requests"}},
                                  {"retry-after": "1"})
            st.append(now)
            self._stamps[key] = st
        is_write = method == "POST"
        if self.fail_rate and self.rng.random() < self.fail_rate:
            self.calls.append((method, path, 500))
            return self._err(500, "INTERNAL", "Upstream timeout")
        resp = self._route(request, method, path)
        lost = is_write and resp.status_code < 300 and self.lost_rate and self.rng.random() < self.lost_rate
        self.calls.append((method, path, 500 if lost else resp.status_code))
        if lost:
            return self._err(500, "INTERNAL", "Upstream timeout")
        return resp

    def _route(self, request: httpx.Request, method: str, path: str) -> httpx.Response:
        parts = [p for p in path.split("/") if p]
        q = request.url.params
        if path == "/v1/ndr" and method == "GET":
            if "awb" in q:
                n = self.ndrs.get(q["awb"])
                data = [n] if n else []
                return self._resp(200, {"data": data, "page": 1, "per_page": len(data), "total": len(data),
                                        "next_page": None})
            status = q.get("status", "open")
            page, per = int(q.get("page", 1)), min(int(q.get("per_page", 50)), 50)
            items = [n for n in self.ndrs.values() if n["status"] == status]
            chunk = items[(page - 1) * per: page * per]
            nxt = page + 1 if page * per < len(items) else None
            return self._resp(200, {"data": chunk, "page": page, "per_page": per, "total": len(items),
                                    "next_page": nxt})
        if len(parts) == 3 and parts[1] == "pincodes":
            pin = parts[2]
            valid = len(pin) == 6 and pin.isdigit() and pin[0] != "0"
            return self._resp(200, {"pincode": pin, "valid": valid, "serviceable": valid and not pin.startswith("99")})
        if path == "/v1/sandbox/ndr" and method == "POST":
            body = json.loads(request.content or b"{}")
            n = self.make_ndr(body.get("reason_code", "CUSTOMER_NOT_REACHABLE"), body.get("language"),
                              name=body.get("customer_name") or "Test")
            return self._resp(201, {k: v for k, v in n.items() if k != "status"})
        if path == "/v1/webhooks":
            return self._resp(200, json.loads(request.content or b"{}"))
        if len(parts) >= 3 and parts[1] == "shipments":
            awb = parts[2]
            shp = self.shipments.get(awb)
            if shp is None:
                return self._err(404, "NOT_FOUND", "No such shipment")
            if method == "GET" and len(parts) == 3:
                return self._resp(200, shp)
            if method == "POST" and len(parts) == 4:
                idem = request.headers.get("idempotency-key")
                if idem and (awb + parts[3], idem) in self.idem:
                    st, body = self.idem[(awb + parts[3], idem)]
                    return self._resp(st, body, {"idempotent-replay": "true"})
                r = self._write(awb, parts[3], json.loads(request.content or b"{}"))
                if idem and r.status_code < 500:
                    self.idem[(awb + parts[3], idem)] = (r.status_code, json.loads(r.content))
                return r
        return self._err(404, "NOT_FOUND", path)

    def _view(self, shp: dict) -> dict:
        return {k: shp[k] for k in ("awb", "status", "next_attempt", "address", "payment_mode", "payment_link",
                                    "opted_out")}

    def _write(self, awb: str, action: str, body: dict) -> httpx.Response:
        shp = self.shipments[awb]
        now = datetime.now(IST).isoformat()
        if action == "reattempt":
            try:
                d = date.fromisoformat(body.get("date", ""))
            except ValueError:
                return self._err(422, "BAD_DATE", "bad date")
            t = self._today()
            if d.weekday() == 6:
                return self._err(422, "SUNDAY", "No deliveries on Sunday")
            if not (t <= d <= t + timedelta(days=3)):
                return self._err(422, "BAD_DATE", f"date must be between {t} and {t + timedelta(days=3)}")
            if body.get("slot") not in ("morning", "afternoon", "evening"):
                return self._err(422, "BAD_SLOT", "slot must be morning, afternoon or evening")
            shp["status"] = "REATTEMPT_SCHEDULED"
            shp["next_attempt"] = {"date": body["date"], "slot": body["slot"]}
            shp["timeline"].append({"at": now, "event": "REATTEMPT_SCHEDULED",
                                    "detail": f"{body['date']} {body['slot']}: {body.get('note', '')}"})
            self.ndrs[awb]["status"] = "closed"
        elif action == "address":
            pin = str(body.get("pincode", ""))
            if not (len(pin) == 6 and pin.isdigit()):
                return self._err(422, "BAD_PINCODE", "pincode must be 6 digits")
            if pin.startswith("99"):
                return self._err(422, "NOT_SERVICEABLE", "We do not deliver to this pincode")
            shp["address"] = {"line1": body.get("line1"), "landmark": body.get("landmark"), "city": body.get("city"),
                              "pincode": pin}
            shp["timeline"].append({"at": now, "event": "ADDRESS_UPDATED", "detail": pin})
        elif action == "payment-mode":
            shp["payment_mode"] = "PREPAID_PENDING"
            shp["payment_link"] = f"https://pay.dellivery.example/{awb}"
            shp["timeline"].append({"at": now, "event": "PAYMENT_MODE_CHANGED", "detail": "prepaid"})
        elif action == "rto":
            shp["status"] = "RTO_CONFIRMED"
            shp["timeline"].append({"at": now, "event": "RTO_CONFIRMED", "detail": body.get("reason", "")})
            self.ndrs[awb]["status"] = "closed"
        elif action == "opt-out":
            shp["opted_out"] = True
            shp["timeline"].append({"at": now, "event": "CUSTOMER_OPTED_OUT", "detail": ""})
        else:
            return self._err(404, "NOT_FOUND", action)
        self.writes_applied.append((awb, action, body))
        return self._resp(200, self._view(shp))

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)
