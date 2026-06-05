from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from hashlib import sha1
from typing import Any, Optional


def _serialize(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, list):
        return [_serialize(item) for item in value]
    if isinstance(value, dict):
        return {key: _serialize(item) for key, item in value.items()}
    return value


@dataclass
class RawEntry:
    posting_date: Optional[str]
    description: str
    amount: Optional[float]
    currency: str
    movement_type: Optional[str] = None
    reference: Optional[str] = None
    balance: Optional[float] = None
    raw_row: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return _serialize(asdict(self))


@dataclass
class RawStatement:
    source: str
    account_id: str
    currency: str
    document_type: str
    source_file: str
    entries: list[RawEntry]
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return _serialize(asdict(self))


@dataclass
class NormalizedTransaction:
    date: str
    description: str
    amount: float
    currency: str
    type: str
    category: str
    source: str
    raw_description: str
    source_file: str
    account_id: str
    document_type: str
    reference: Optional[str]
    confidence: float
    needs_review: bool
    transfer_group: Optional[str] = None
    metadata: dict[str, Any] = field(default_factory=dict)
    id: str = field(init=False)

    def __post_init__(self) -> None:
        digest = sha1(
            "|".join(
                [
                    self.date,
                    self.description,
                    f"{self.amount:.2f}",
                    self.currency,
                    self.source,
                    self.account_id,
                    self.reference or "",
                ]
            ).encode("utf-8")
        ).hexdigest()
        self.id = digest[:16]

    def to_dict(self) -> dict[str, Any]:
        return _serialize(asdict(self))

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "NormalizedTransaction":
        payload = dict(payload)
        payload.pop("id", None)
        return cls(**payload)
