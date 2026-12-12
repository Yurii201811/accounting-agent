"""Lossless JSON boundaries shared by synthetic intake and evidence checks."""

from __future__ import annotations

import hashlib
import json
from typing import Any


def canonical_json(value: Any) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def hash_payload(value: Any) -> str:
    return sha256_text(canonical_json(value))


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON object keys are not allowed.")
        result[key] = value
    return result


def read_json_object(data: bytes) -> dict[str, Any]:
    """Reject ambiguous input before canonicalization or browser round-trips."""
    try:
        result = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique_object)
        if not isinstance(result, dict):
            raise ValueError("A JSON object is required.")
        # Also catches non-finite exponents and unpaired surrogate escapes.
        canonical_json(result).encode("utf-8")
    except (UnicodeError, RecursionError, json.JSONDecodeError) as exc:
        raise ValueError("The request is not valid JSON. Use a UTF-8 JSON object.") from exc
    return result
