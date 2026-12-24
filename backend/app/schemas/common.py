"""Shared Pydantic v2 types for consistent API serialization.

All API timestamps serialize strictly as ISO 8601 UTC strings ending in `Z`
(e.g., `2026-12-23T17:05:12.123456Z`). Nullable timestamps use `UTCDatetime | None`
which serializes to `string | null` in JSON and TypeScript.
"""

from datetime import UTC, datetime
from typing import Annotated

from pydantic import AfterValidator, PlainSerializer


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _serialize_iso_utc(value: datetime) -> str:
    return _ensure_utc(value).isoformat().replace("+00:00", "Z")


UTCDatetime = Annotated[
    datetime,
    AfterValidator(_ensure_utc),
    PlainSerializer(_serialize_iso_utc, return_type=str, when_used="json"),
]
