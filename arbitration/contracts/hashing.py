from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel


def _normalize_value(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return _normalize_value(value.model_dump(mode="python"))
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError(f"Cannot canonicalize non-finite Decimal: {value!r}")
        if value == 0:
            return "0"
        return format(value.normalize(), "f")
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return dt.astimezone(UTC).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _normalize_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_normalize_value(item) for item in value]
    if isinstance(value, (set, frozenset)):
        normalized_items = [_normalize_value(item) for item in value]
        return sorted(normalized_items, key=lambda x: json.dumps(x, sort_keys=True))
    return value


def canonical_json_dumps(payload: BaseModel | dict[str, Any]) -> str:
    """Serialize a BaseModel or dict into canonical sorted UTF-8 JSON."""
    raw = payload.model_dump(mode="python") if isinstance(payload, BaseModel) else payload
    normalized = _normalize_value(raw)
    return json.dumps(normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_canonical_sha256(payload: BaseModel | dict[str, Any]) -> str:
    """Compute lowercase SHA-256 hex digest over canonical JSON representation."""
    serialized = canonical_json_dumps(payload)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()
