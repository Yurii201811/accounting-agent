"""Typed models for fixture-only bank reconciliation proposals."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from typing import Any, Mapping

from accounting_agent.jurisdictions import get_currency_spec


def _amount(value: Any, field_name: str = "amount_minor") -> None:
    if type(value) is not int:
        raise ValueError(f"{field_name} must be an integer in minor units")


def _identifier(value: Any, label: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} identifiers must be non-empty strings")
    if value != value.strip():
        raise ValueError(f"{label} identifiers must not have surrounding whitespace")


def _date(value: Any, field_name: str = "date") -> date:
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError):
        parsed = None
    if parsed is None or parsed.isoformat() != value:
        raise ValueError(f"{field_name} must be a valid YYYY-MM-DD date")
    return parsed


def _text(data: Mapping[str, Any], key: str, default: str = "") -> str:
    value = data.get(key)
    if value is None:
        return default
    if not isinstance(value, str):
        raise ValueError(f"{key} must be text")
    return value


class MatchTargetType(str, Enum):
    CUSTOMER_INVOICE = "customer_invoice"
    SUPPLIER_INVOICE = "supplier_invoice"
    RECEIPT = "receipt"
    VOUCHER = "voucher"


@dataclass(frozen=True)
class BankTransaction:
    transaction_id: str
    date: date
    amount_minor: int
    currency: str
    counterparty: str
    reference: str
    bank_account: str
    source: str

    def __post_init__(self) -> None:
        _identifier(self.transaction_id, "Bank transaction")
        _amount(self.amount_minor)
        object.__setattr__(self, "currency", _supported_currency(self.currency))

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "BankTransaction":
        return cls(
            transaction_id=data.get("transaction_id"),
            date=_date(data.get("date")),
            amount_minor=data.get("amount_minor"),
            currency=data.get("currency"),
            counterparty=_text(data, "counterparty"),
            reference=_text(data, "reference"),
            bank_account=_text(data, "bank_account"),
            source=_text(data, "source", "fixture"),
        )

    @property
    def direction(self) -> str:
        if self.amount_minor > 0:
            return "inflow"
        if self.amount_minor < 0:
            return "outflow"
        return "zero"

    def to_dict(self) -> dict[str, Any]:
        return {
            "transaction_id": self.transaction_id,
            "date": self.date.isoformat(),
            "amount_minor": self.amount_minor,
            "currency": self.currency,
            "counterparty": self.counterparty,
            "reference": self.reference,
            "bank_account": self.bank_account,
            "source": self.source,
            "direction": self.direction,
        }


@dataclass(frozen=True)
class MatchTarget:
    target_id: str
    target_type: MatchTargetType
    date: date
    amount_minor: int
    currency: str
    counterparty: str
    reference: str
    source: str
    due_date: date | None = None
    remaining_amount_minor: int | None = None
    counterparty_id: str | None = None
    counterparty_known: bool = True
    bank_account: str | None = None
    description: str = ""
    status: str = "open"
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _identifier(self.target_id, "Open item")
        _amount(self.amount_minor)
        if self.remaining_amount_minor is not None:
            _amount(self.remaining_amount_minor, "remaining_amount_minor")
        if not isinstance(self.counterparty_known, bool):
            raise ValueError("counterparty_known must be a boolean")
        if not isinstance(self.metadata, Mapping):
            raise ValueError("metadata must be an object")
        if not isinstance(self.metadata.get("bank_details_changed", False), bool):
            raise ValueError("metadata.bank_details_changed must be a boolean")
        references = self.metadata.get("alternate_references", ())
        if not isinstance(references, (list, tuple)) or not all(
            isinstance(ref, str) and ref.strip() for ref in references
        ):
            raise ValueError("metadata.alternate_references must contain non-empty strings")
        object.__setattr__(self, "currency", _supported_currency(self.currency))

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "MatchTarget":
        due_date = data.get("due_date")
        try:
            target_type = MatchTargetType(data.get("target_type"))
        except ValueError as exc:
            raise ValueError("target_type must identify a supported open item type") from exc
        return cls(
            target_id=data.get("target_id"),
            target_type=target_type,
            date=_date(data.get("date")),
            due_date=_date(due_date, "due_date") if due_date is not None else None,
            amount_minor=data.get("amount_minor"),
            remaining_amount_minor=data.get("remaining_amount_minor"),
            currency=data.get("currency"),
            counterparty=_text(data, "counterparty"),
            reference=_text(data, "reference"),
            counterparty_id=_text(data, "counterparty_id") or None,
            counterparty_known=data.get("counterparty_known", False),
            bank_account=_text(data, "bank_account") or None,
            source=_text(data, "source", "fixture"),
            description=_text(data, "description"),
            status=_text(data, "status", "open"),
            metadata=data.get("metadata", {}),
        )

    @property
    def expected_amount_minor(self) -> int:
        if self.remaining_amount_minor is not None:
            return self.remaining_amount_minor
        return self.amount_minor

    @property
    def direction(self) -> str:
        if self.expected_amount_minor > 0:
            return "inflow"
        if self.expected_amount_minor < 0:
            return "outflow"
        return "zero"

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_id": self.target_id,
            "target_type": self.target_type.value,
            "date": self.date.isoformat(),
            "due_date": self.due_date.isoformat() if self.due_date else None,
            "amount_minor": self.amount_minor,
            "remaining_amount_minor": self.remaining_amount_minor,
            "expected_amount_minor": self.expected_amount_minor,
            "currency": self.currency,
            "counterparty": self.counterparty,
            "reference": self.reference,
            "counterparty_id": self.counterparty_id,
            "counterparty_known": self.counterparty_known,
            "bank_account": self.bank_account,
            "source": self.source,
            "description": self.description,
            "status": self.status,
            "metadata": dict(self.metadata),
            "direction": self.direction,
        }


@dataclass(frozen=True)
class MatchCandidate:
    transaction_id: str
    target_id: str
    target_type: MatchTargetType
    confidence: float
    amount_delta_minor: int
    date_delta_days: int
    score_breakdown: Mapping[str, float]
    explanations: tuple[str, ...]
    flags: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "transaction_id": self.transaction_id,
            "target_id": self.target_id,
            "target_type": self.target_type.value,
            "confidence": self.confidence,
            "amount_delta_minor": self.amount_delta_minor,
            "date_delta_days": self.date_delta_days,
            "score_breakdown": dict(self.score_breakdown),
            "explanations": list(self.explanations),
            "flags": list(self.flags),
        }


def _supported_currency(value: Any) -> str:
    """Return a canonical supported code without inventing missing evidence."""

    code = str(value).strip().upper() if value is not None else ""
    if not code:
        raise ValueError("currency must be explicitly provided")
    get_currency_spec(code)
    return code
