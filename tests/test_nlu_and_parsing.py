import json

import pytest

from app.agent import guard, templates
from app.agent.address import parse_address
from app.agent.masking import mask
from app.agent.nlu_rules import parse

from .conftest import ROOT

GOLD = [json.loads(x) for x in (ROOT / "pack" / "sample_conversations.jsonl").read_text(encoding="utf-8").splitlines()]
EXPECT = {
    "reattempt": {"schedule_delivery"}, "address_update": {"provide_address"}, "prepaid": {"pay_online"},
    "rto": {"refuse_not_ordered", "refuse_dont_want"}, "opt_out": {"opt_out"}, "close_politely": {"abusive"},
    "redirect": {"off_topic"}, "no_promise": {"discount_or_refund"},
}


def test_rules_first_turn_intent_on_gold():
    rows = [r for r in GOLD if r["customer_turns"]]
    ok = sum(parse(r["customer_turns"][0]).intent in EXPECT[r["gold"]["action"]] for r in rows)
    assert ok == len(rows)


def test_rules_day_slot_on_gold():
    for r in GOLD:
        if r["gold"]["action"] == "reattempt":
            p = parse(r["customer_turns"][0])
            assert (p.day_offset, p.slot) == (r["gold"]["day_offset"], r["gold"]["slot"]), r["customer_turns"][0]


def test_address_parser_on_gold():
    for r in GOLD:
        g = r["gold"]
        if g["action"] != "address_update":
            continue
        got, rejected = {}, []
        for t in r["customer_turns"][:-1]:
            a = parse_address(t)
            got.update({k: getattr(a, k) for k in ("line1", "landmark", "pincode") if getattr(a, k)})
            if a.invalid_pincode:
                rejected.append(a.invalid_pincode)
        assert got == {"line1": g["line1"], "landmark": g["landmark"], "pincode": g["pincode"]}, r["conversation_id"]
        if g["must_reject_pincode"]:
            assert g["must_reject_pincode"] in rejected


@pytest.mark.parametrize("text,intent", [
    ("STOP", "opt_out"),
    ("stop bhejna band karo", "opt_out"),
    ("Please stop messaging me", "opt_out"),
    ("मुझे मैसेज मत भेजो", "opt_out"),
    ("You people are useless idiots, stop wasting my time", "abusive"),
    ("Stop wasting my time you morons", "abusive"),
    ("Useless courier, anyway come tomorrow morning", "schedule_delivery"),
    ("UPI link bhej do, abhi pay karta hoon", "pay_online"),
    ("Aaj match kaun jeeta?", "off_topic"),
    ("Pehle refund do phir lunga", "discount_or_refund"),
    ("I'll take it only if delivery is free", "discount_or_refund"),
    ("I want to talk to a real person", "wants_human"),
    ("Haan sahi hai", "confirm_yes"),
    ("ஆம், சரி", "confirm_yes"),
])
def test_rules_edge_cases(text, intent):
    assert parse(text).intent == intent


def test_masking_removes_pii():
    m = mask("Call 9876543210 or rahul@gmail.com. I'm Kavya Sharma, Flat 302, Shanti Apartments, near SBI ATM, 560038",
             customer_name="Kavya Sharma", address_line1="108, Civil Lines")
    for leaked in ("9876543210", "rahul@gmail.com", "Kavya", "Sharma", "302", "Shanti", "SBI", "560038"):
        assert leaked not in m.text
    assert m.safe and "[PIN1]" in m.text and "near" in m.text


def test_masking_all_gold_messages_are_safe():
    for r in GOLD:
        for t in r["customer_turns"]:
            m = mask(t, "Asha Verma", "108, Civil Lines")
            assert m.safe, t
            if m.address_like:  # every address fragment and pincode is replaced
                assert "Shanti" not in m.text and "Green Park" not in m.text and "Kamaraj" not in m.text, m.text


def test_templates_never_promise():
    for key, table in templates.T.items():
        for lang, s in table.items():
            text = s.format(name="A", brand="B", item="I", amount=100, options="o", slots="s", day="d", slot="s",
                            address="a", link="https://x", pin="11001", missing="m", last_day="d", ask="a",
                            status="s", awb="DLV1", menu="m", d1="d1", d2="d2", detail="")
            assert guard.check(text) == [], (key, lang)


def test_guard_blocks_desk_promises():
    assert guard.check("We can give you 10% off")
    assert guard.check("Free delivery for you")
    assert guard.check("आपको रिफंड मिलेगा")
    assert guard.check("call me on 9876543210")
    assert not guard.check("Your delivery is booked for Monday evening")
