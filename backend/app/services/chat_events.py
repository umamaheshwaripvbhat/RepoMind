"""Redis Streams event bus and cooperative cancellation flags for durable Stage 5 chat runs."""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import redis

from app.core.config import get_settings

logger = logging.getLogger(__name__)

CHAT_STREAM_TTL_SECONDS = 3600
CHAT_CANCEL_TTL_SECONDS = 3600
_REDIS_STREAM_ID_RE = re.compile(r"^\d+-\d+$")


def normalize_stream_cursor(last_event_id: str | None) -> str:
    """Validate an incoming Last-Event-ID cursor for Redis XREAD.

    Returns a valid `<ms>-<seq>` Redis Stream ID (defaulting to `"0-0"`).
    """
    if not last_event_id:
        return "0-0"
    candidate = last_event_id.strip()
    if _REDIS_STREAM_ID_RE.match(candidate):
        return candidate
    return "0-0"

_redis_client_override: Any | None = None


def set_chat_redis_client_override(client: Any | None) -> None:
    """Inject a mock/in-memory Redis client during automated testing."""
    global _redis_client_override
    _redis_client_override = client


def chat_stream_key(run_id: UUID | str) -> str:
    return f"chat:run:{run_id}:events"


def _chat_seq_key(run_id: UUID | str) -> str:
    return f"chat:run:{run_id}:seq"


def _chat_cancel_key(run_id: UUID | str) -> str:
    return f"chat:run:{run_id}:cancel"


def _get_redis() -> Any:
    if _redis_client_override is not None:
        return _redis_client_override
    settings = get_settings()
    return redis.Redis.from_url(
        settings.redis_url,
        socket_connect_timeout=1.5,
        socket_timeout=2.0,
        decode_responses=True,
    )


def publish_chat_event(
    *,
    run_id: UUID,
    event_type: str,
    payload: dict[str, Any],
    redis_client: Any | None = None,
) -> tuple[str | None, int]:
    """Publish a sequenced SSE event to Redis Stream `chat:run:{run_id}:events`."""
    client = redis_client or _get_redis()
    close_after = redis_client is None and _redis_client_override is None
    event_id = f"cevt_{uuid4().hex[:16]}"
    timestamp = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    try:
        seq_key = _chat_seq_key(run_id)
        sequence = int(client.incr(seq_key))
        client.expire(seq_key, CHAT_STREAM_TTL_SECONDS)

        envelope = {
            "event_id": event_id,
            "sequence": sequence,
            "run_id": str(run_id),
            "type": event_type,
            "timestamp": timestamp,
            **payload,
        }
        key = chat_stream_key(run_id)
        stream_id = client.xadd(
            key,
            {
                "type": event_type,
                "sequence": str(sequence),
                "data": json.dumps(envelope, separators=(",", ":")),
            },
            maxlen=4000,
            approximate=True,
        )
        client.expire(key, CHAT_STREAM_TTL_SECONDS)
        return str(stream_id), sequence
    except Exception as exc:
        logger.debug("Failed to publish chat event to Redis: %s", exc.__class__.__name__)
        return None, 0
    finally:
        if close_after and hasattr(client, "close"):
            client.close()


def read_chat_stream_events(
    run_id: UUID,
    *,
    last_id: str = "0-0",
    block_ms: int = 1000,
    count: int = 100,
    redis_client: Any | None = None,
) -> list[tuple[str, str, dict[str, Any]]]:
    """Read new events after `last_id` from Redis Stream `chat:run:{run_id}:events`."""
    client = redis_client or _get_redis()
    close_after = redis_client is None and _redis_client_override is None
    try:
        rows = client.xread(
            {chat_stream_key(run_id): last_id},
            block=block_ms,
            count=count,
        )
        if not rows:
            return []
        parsed: list[tuple[str, str, dict[str, Any]]] = []
        for _stream, entries in rows:
            for stream_id, fields in entries:
                sid = str(stream_id)
                evt_type = str(fields.get("type", "status"))
                raw_data = fields.get("data")
                if raw_data:
                    data = json.loads(raw_data)
                else:
                    data = dict(fields)
                # Keep payload `event_id` strictly identical to SSE `id:` & Last-Event-ID cursor
                data["event_id"] = sid
                if "sequence" in fields and "sequence" not in data:
                    data["sequence"] = int(fields["sequence"])
                parsed.append((sid, evt_type, data))
        return parsed
    except Exception as exc:
        logger.debug("Failed to read chat stream from Redis: %s", exc.__class__.__name__)
        return []
    finally:
        if close_after and hasattr(client, "close"):
            client.close()


def request_chat_run_cancel(run_id: UUID, *, redis_client: Any | None = None) -> None:
    client = redis_client or _get_redis()
    close_after = redis_client is None and _redis_client_override is None
    try:
        client.set(_chat_cancel_key(run_id), "1", ex=CHAT_CANCEL_TTL_SECONDS)
    except Exception as exc:
        logger.debug("Failed to set chat cancel flag: %s", exc.__class__.__name__)
    finally:
        if close_after and hasattr(client, "close"):
            client.close()


def clear_chat_run_cancel(run_id: UUID, *, redis_client: Any | None = None) -> None:
    client = redis_client or _get_redis()
    close_after = redis_client is None and _redis_client_override is None
    try:
        client.delete(_chat_cancel_key(run_id))
    except Exception:
        pass
    finally:
        if close_after and hasattr(client, "close"):
            client.close()


def is_chat_run_cancelled_in_redis(run_id: UUID, *, redis_client: Any | None = None) -> bool:
    client = redis_client or _get_redis()
    close_after = redis_client is None and _redis_client_override is None
    try:
        return bool(client.get(_chat_cancel_key(run_id)))
    except Exception:
        return False
    finally:
        if close_after and hasattr(client, "close"):
            client.close()


def format_chat_sse(event: str, data: dict[str, Any], event_id: str | None = None) -> str:
    lines: list[str] = []
    if event_id:
        lines.append(f"id: {event_id}")
    lines.append(f"event: {event}")
    lines.append(f"data: {json.dumps(data, separators=(',', ':'))}")
    return "\n".join(lines) + "\n\n"
