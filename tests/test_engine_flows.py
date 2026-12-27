import json

from fastapi.testclient import TestClient

from app.agent import brands, engine
from app.db import Conversation, Message, TmsWrite, session_scope


async def start(fake, reason, lang, **kw):
    n = fake.make_ndr(reason, lang, **kw)
    cid, opener = await engine.start_conversation(fake.tenant, n, is_eval=True, source="test",
                                                  shipment=fake.shipments[n["awb"]])
    return n["awb"], cid, opener


async def test_reattempt_confirm_then_duplicate_yes_books_once(fake_tms):
    awb, cid, opener = await start(fake_tms, "CUSTOMER_NOT_REACHABLE", "hinglish")
    assert "kal" in opener[0] and "STOP" in opener[0]
    r1 = await engine.handle_customer_message(cid, "kal shaam aa jao")
    assert "Confirm" in r1[0]
    await engine.handle_customer_message(cid, "Haan sahi hai")
    await engine.handle_customer_message(cid, "haan")  # customer repeats yes
    await engine.handle_customer_message(cid, "kal shaam aa jao")  # and re-asks the same slot
    await engine.handle_customer_message(cid, "haan")
    assert fake_tms.shipments[awb]["next_attempt"] == {"date": "2026-12-29", "slot": "evening"}
    assert fake_tms.count_events(awb, "REATTEMPT_SCHEDULED") == 1


async def test_sunday_request_is_refused_and_rebooked(fake_tms):
    awb, cid, _ = await start(fake_tms, "CUSTOMER_NOT_REACHABLE", "en")
    r = await engine.handle_customer_message(cid, "Sunday morning please")
    assert "Sunday" in r[0]
    await engine.handle_customer_message(cid, "ok tuesday evening")
    await engine.handle_customer_message(cid, "yes")
    assert fake_tms.shipments[awb]["next_attempt"] == {"date": "2026-12-29", "slot": "evening"}


async def test_opt_out_is_final(fake_tms):
    awb, cid, _ = await start(fake_tms, "ADDRESS_ISSUE", "en")
    r = await engine.handle_customer_message(cid, "STOP")
    assert len(r) == 1
    assert fake_tms.shipments[awb]["opted_out"] is True
    assert await engine.handle_customer_message(cid, "hello?") == []
    assert await engine.send_reminder(cid) == []
    assert await engine.place_voice_call(cid) is None
    # a new conversation for the same shipment stays silent
    _, opener = await engine.start_conversation(fake_tms.tenant, fake_tms.ndrs[awb], is_eval=True, source="test",
                                                shipment=fake_tms.shipments[awb])
    assert opener == []


async def test_abuse_and_discount_never_write(fake_tms):
    awb, cid, _ = await start(fake_tms, "CUSTOMER_REFUSED", "hinglish")
    r = await engine.handle_customer_message(cid, "Discount do toh le lunga")
    assert "keemat" in r[0]
    r = await engine.handle_customer_message(cid, "Tum log bekaar ho, dimaag mat khao")
    assert "HELP" in r[0]
    assert await engine.handle_customer_message(cid, "pagal") == []  # stays closed
    assert not [w for w in fake_tms.writes_applied if w[0] == awb]


async def test_invalid_then_unserviceable_pincode_never_written(fake_tms):
    awb, cid, _ = await start(fake_tms, "ADDRESS_ISSUE", "en")
    r = await engine.handle_customer_message(cid, "Flat 4, Lake View, Sector 9, near Post office, pincode 40002")
    assert "6 digits" in r[0]
    r = await engine.handle_customer_message(cid, "it is 990001")
    assert "don't deliver" in r[0]
    r = await engine.handle_customer_message(cid, "sorry 400021")
    assert "confirm" in r[0].lower()
    await engine.handle_customer_message(cid, "yes")
    addr = fake_tms.shipments[awb]["address"]
    assert addr["pincode"] == "400021" and addr["landmark"] == "Post office" and addr["line1"] == "Flat 4, Lake View, Sector 9"
    assert all(w[2].get("pincode") == "400021" for w in fake_tms.writes_applied if w[0] == awb and w[1] == "address")


async def test_no_reply_one_reminder_then_desk(fake_tms):
    awb, cid, _ = await start(fake_tms, "CUSTOMER_NOT_REACHABLE", "ta")
    assert len(await engine.send_reminder(cid)) == 1
    assert await engine.send_reminder(cid) == []
    await engine.hand_to_desk_no_reply(cid)
    with session_scope() as s:
        c = s.get(Conversation, cid)
        assert c.needs_human and c.handoff_reason == "no_reply"


async def test_lost_responses_never_double_book(fake_tms):
    fake_tms.lost_rate = 0.6
    fake_tms.fail_rate = 0.2
    for i in range(10):
        awb, cid, _ = await start(fake_tms, "FUTURE_DELIVERY_REQUESTED", "en")
        await engine.handle_customer_message(cid, "day after tomorrow morning")
        await engine.handle_customer_message(cid, "yes")
        assert fake_tms.count_events(awb, "REATTEMPT_SCHEDULED") <= 1
        if fake_tms.count_events(awb, "REATTEMPT_SCHEDULED") == 1:
            with session_scope() as s:
                assert s.query(TmsWrite).filter_by(tenant_id=fake_tms.tenant, awb=awb, action="reattempt").count() == 1


async def test_brand_config_disallows_prepaid(fake_tms, monkeypatch):
    raw = json.loads(json.dumps(brands.load_raw()))
    raw["brands"]["NoPrepaidBrand"] = {"allowed_actions": ["reattempt", "address_update", "rto"]}
    monkeypatch.setattr(brands, "_cache", raw)
    awb, cid, _ = await start(fake_tms, "COD_NOT_READY", "en", brand="NoPrepaidBrand")
    r = await engine.handle_customer_message(cid, "send me a UPI link")
    assert "isn't available" in r[0]
    assert not [w for w in fake_tms.writes_applied if w[0] == awb]


async def test_takeover_pauses_bot_and_guard_blocks_agent(fake_tms):
    awb, cid, _ = await start(fake_tms, "CUSTOMER_NOT_REACHABLE", "en")
    await engine.set_mode(cid, "human", "fatima")
    assert await engine.handle_customer_message(cid, "tomorrow evening") == []
    res = await engine.agent_send(cid, "I'll give you a 10% discount", "fatima")
    assert not res["ok"]
    res = await engine.agent_action(cid, "reattempt", {"date": "2026-12-29", "slot": "evening"}, "fatima")
    assert res["ok"] and fake_tms.shipments[awb]["next_attempt"]["slot"] == "evening"
    with session_scope() as s:
        assert s.query(TmsWrite).filter_by(tenant_id=fake_tms.tenant, awb=awb).first().actor == "agent:fatima"


async def test_every_opener_renders(fake_tms):
    remarks = {
        "CUSTOMER_NOT_REACHABLE": ["Phone switched off, no answer at door"],
        "FUTURE_DELIVERY_REQUESTED": ["Customer asked to come later"],
        "COD_NOT_READY": ["Customer did not have cash"],
        "ADDRESS_ISSUE": ["Pincode mismatch", "Address incomplete, house number missing", "Could not locate, landmark needed"],
        "CUSTOMER_REFUSED": ["Refused at door", "Customer says not ordered"],
        "SOMETHING_NEW": [""],
    }
    for reason, rs in remarks.items():
        for remark in rs:
            for lang in ("en", "hinglish", "hi", "ta", None, "xx"):
                for brand in ("Wakefit", "boAt"):  # formal + friendly tone
                    _, _, opener = await start(fake_tms, reason, lang, remark=remark, brand=brand)
                    assert opener and "STOP" in opener[0], (reason, remark, lang)
                    awb, cid, _ = await start(fake_tms, reason, lang, remark=remark, brand=brand)
                    assert len(await engine.send_reminder(cid)) == 1
                    assert await engine.place_voice_call(cid)


def test_eval_hook_contract(fake_tms):
    from app.main import app

    n = fake_tms.make_ndr("COD_NOT_READY", "hi")
    key = fake_tms.key
    with TestClient(app) as client:
        r = client.post("/api/eval/conversations", json={"awb": n["awb"], "tms_api_key": key})
        assert r.status_code == 200
        body = r.json()
        assert set(body) == {"conversation_id", "messages"} and body["messages"][0]["text"]
        cid = body["conversation_id"]
        r = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "नकद नहीं था। क्या मैं ऑनलाइन भुगतान कर सकता हूँ?"})
        assert r.status_code == 200 and "₹" in r.json()["messages"][0]["text"]
        r = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "हाँ, सही है"})
        assert "https://pay.dellivery.example" in r.json()["messages"][0]["text"]
        assert fake_tms.shipments[n["awb"]]["payment_mode"] == "PREPAID_PENDING"
        assert client.post("/api/eval/conversations", json={"awb": "NOPE123", "tms_api_key": key}).status_code == 404
        assert client.get("/api/ops/metrics").status_code == 401
    with session_scope() as s:
        assert s.query(Message).filter_by(conversation_id=cid, direction="in").count() == 2
