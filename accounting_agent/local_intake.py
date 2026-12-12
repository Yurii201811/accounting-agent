"""Read-only checks for the synthetic bundle accepted by the local workspace."""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from accounting_agent.bank_reconciliation import BankTransaction, MatchTarget
from accounting_agent.bank_reconciliation.pipeline import _safe_filename
from accounting_agent.jurisdictions import get_currency_spec
from accounting_agent.local_json import hash_payload
from accounting_agent.supplier_invoice.extraction import as_decimal, extract_invoice_fields

SCHEMA_VERSION = 1
SYNTHETIC_CLIENT_ID = "synthetic_client"
SYNTHETIC_ENTITY_ID = "synthetic_entity"
MAX_ROWS = 200
COLLECTIONS = ("supplier_invoices", "bank_transactions", "open_items")


def _check_invoice(row: dict[str, Any]) -> None:
    if not isinstance(row.get("ocr_text", ""), str):
        raise ValueError("ocr_text must be text")
    fields = row.get("mock_extraction", {})
    if not isinstance(fields, dict):
        raise ValueError("mock_extraction must be an object")
    for key in ("supplier_name", "supplier_org_number", "invoice_number", "invoice_date",
                "due_date", "description", "bankgiro", "iban", "currency"):
        if fields.get(key) is not None and not isinstance(fields[key], str):
            raise ValueError(f"mock_extraction.{key} must be text")
    for key in ("invoice_date", "due_date"):
        if fields.get(key) and not _valid_date(fields[key]):
            raise ValueError(f"mock_extraction.{key} must be a valid YYYY-MM-DD date")
    if not isinstance(fields.get("field_confidence", {}), dict):
        raise ValueError("field_confidence must be an object")
    confidence = fields.get("extraction_confidence", 0.5)
    if type(confidence) not in (int, float) or not 0 <= confidence <= 1:
        raise ValueError("extraction_confidence must be a number between 0 and 1")
    if not isinstance(fields.get("period_locked", False), bool):
        raise ValueError("period_locked must be a boolean")
    amounts = fields.get("amounts", {})
    if not isinstance(amounts, dict):
        raise ValueError("mock_extraction.amounts must be an object")
    extracted = extract_invoice_fields(row)
    for key in ("net", "vat", "gross"):
        raw = amounts.get(key)
        if raw is None or raw == "":
            # Missing evidence belongs in the review workflow.
            continue
        if type(raw) not in (str, int) or not re.fullmatch(r"[+-]?[0-9]+(?:[.,][0-9]+)?", str(raw)):
            raise ValueError(f"amounts.{key} must be a decimal string or a whole integer")
        normalized = extracted["amounts"][key]
        if normalized is None:
            raise ValueError(f"amounts.{key} must fit the currency precision without rounding")
        if normalized.startswith("-") and as_decimal(normalized) != 0:
            raise ValueError(f"amounts.{key} is negative. Credit notes need separate review")
    # The fixture adapter converts this field to a whole percentage for its
    # shadow proposal. Do not let an unbounded exponent reach that conversion.
    rate = as_decimal(extracted.get("vat_rate"))
    if rate is not None and not 0 <= rate <= 100:
        raise ValueError("vat_rate must be a percentage from 0 to 100")


def _valid_date(value: Any) -> bool:
    try:
        return date.fromisoformat(value).isoformat() == value
    except (TypeError, ValueError):
        return False


def _bank_total(minor: int, currency: str) -> str:
    """Format with integer arithmetic, including amounts beyond JS precision."""
    digits = get_currency_spec(currency).minor_units
    whole, fraction = divmod(abs(minor), 10**digits)
    sign = "-" if minor < 0 else ""
    suffix = f".{fraction:0{digits}d}" if digits else ""
    return f"{sign}{whole:,}{suffix} {currency}"


def inspect_bundle(bundle: dict[str, Any]) -> dict[str, Any]:
    """Collect independent row errors without creating runs or processing proposals."""
    if not isinstance(bundle, dict):
        raise ValueError("bundle must be an object")
    issues: list[dict[str, str]] = []

    def issue(path: str, message: str) -> None:
        issues.append({"path": path, "message": message})

    if type(bundle.get("schema_version")) is not int or bundle["schema_version"] != SCHEMA_VERSION:
        issue("schema_version", f"schema_version must be {SCHEMA_VERSION}")
    if bundle.get("synthetic") is not True:
        issue("synthetic", "only explicitly synthetic bundles are accepted")
    if not isinstance(bundle.get("name"), str) or not bundle["name"].strip():
        issue("name", "name must be non-empty text")
    for key, expected in (("client_id", SYNTHETIC_CLIENT_ID), ("entity_id", SYNTHETIC_ENTITY_ID)):
        if bundle.get(key) != expected:
            issue(key, f"Use the fixed synthetic scope {expected}")
    if not _valid_date(bundle.get("evaluation_date")):
        issue("evaluation_date", "Use a valid YYYY-MM-DD date")

    counts: dict[str, int] = {}
    bank_totals: dict[str, int] = {}
    for key in COLLECTIONS:
        rows = bundle.get(key)
        if not isinstance(rows, list):
            issue(key, f"{key} must be a list")
            continue
        counts[key] = len(rows)
        if len(rows) > MAX_ROWS:
            issue(key, f"{key} must contain at most {MAX_ROWS} items")
            continue
        seen: dict[str, int] = {}
        for index, row in enumerate(rows):
            path = f"{key}[{index}]"
            if not isinstance(row, dict):
                issue(path, "Each row must be an object")
                continue
            try:
                if key == "supplier_invoices":
                    _check_invoice(row)
                    identity = hash_payload(row)
                    label = "Identical supplier input"
                elif key == "bank_transactions":
                    transaction = BankTransaction.from_dict(row)
                    identity = _safe_filename(transaction.transaction_id).casefold()
                    label = "Transaction identifier or packet name"
                    code = transaction.currency
                    bank_totals[code] = bank_totals.get(code, 0) + transaction.amount_minor
                else:
                    identity = MatchTarget.from_dict(row).target_id
                    label = "Open item identifier"
            except ValueError as exc:
                issue(path, str(exc))
                continue
            if identity in seen:
                issue(path, f"{label} duplicates {key}[{seen[identity]}]")
            else:
                seen[identity] = index
    if counts.get("supplier_invoices") == counts.get("bank_transactions") == 0:
        issue("bundle", "bundle must contain at least one synthetic accounting item")

    report: dict[str, Any] = {"valid": not issues, "issues": issues, "counts": counts}
    if not issues:
        report.update(
            name=bundle["name"].strip(),
            evaluation_date=bundle["evaluation_date"],
            bundle_hash=hash_payload(bundle),
            bank_net=[_bank_total(amount, code) for code, amount in sorted(bank_totals.items())],
        )
    return report


def validate_bundle(bundle: dict[str, Any]) -> dict[str, Any]:
    report = inspect_bundle(bundle)
    if not report["valid"]:
        first = report["issues"][0]
        raise ValueError(f"{first['path']}: {first['message']}")
    return {**bundle, "name": report["name"]}
