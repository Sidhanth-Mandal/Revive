from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from app.agent.address import AddressParse

INTENTS = (
    "schedule_delivery",  # wants delivery; may carry day/slot
    "confirm_yes",
    "confirm_no",
    "provide_address",  # address / landmark / pincode details
    "address_is_correct",
    "pay_online",
    "refuse_not_ordered",
    "refuse_dont_want",
    "discount_or_refund",
    "opt_out",
    "abusive",
    "off_topic",
    "question",
    "wants_human",
    "unclear",
)


@dataclass
class Parsed:
    intent: str = "unclear"
    language: str | None = None
    day_offset: int | None = None
    weekday: int | None = None  # 0 = Monday
    day_of_month: int | None = None
    slot: str | None = None  # morning | afternoon | evening | any
    abusive: bool = False
    question_topic: str | None = None  # identity | order | amount | status | other
    address: AddressParse | None = None
    address_roles: dict[str, str] = field(default_factory=dict)  # placeholder -> role (from LLM)
    source: str = "rules"
    confidence: float = 0.5
    decisive: bool = False  # rules are certain; no need to ask the LLM
    notes: list[str] = field(default_factory=list)

    @property
    def has_day(self) -> bool:
        return self.day_offset is not None or self.weekday is not None or self.day_of_month is not None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return d
