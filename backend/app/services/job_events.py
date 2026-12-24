"""Redis Streams job event publisher/reader with event_id, monotonic sequence, and cancel flags."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import redis

from app.core.config import get_settings

logger = logging.getLogger(__name__)

JOB_STREAM_TTL_SECONDS = 3600
JOB_CANCEL_TTL_SECONDS = 3600

# In-process fallback sequence counter used only when Redis is unavailable
_fallback_sequences: dict[str, int] = {}


def _stream_key(job_id: UUID | str) -> str:
    return f"job:events:{job_id}"


def _seq_key(job_id: UUID | str) -> str:
    return f"job:seq:{job_id}"


def _cancel_key(job_id: UUID | str) -> str:
    return f"job:cancel:{job_id}"


def _get_redis() -> redis.Redis:
    settings = get_settings()
    return redis.Redis.from_url(
        settings.redis_url,
        socket_connect_timeout=1.5,
        socket_timeout=2.0,
        decode_responses=True,
    )


def _next_fallback_sequence(job_id: UUID | str) -> int:
    key = str(job_id)
    next_val = _fallback_sequences.get(key, 0) + 1
    _fallback_sequences[key] = next_val
    return next_val


def publish_job_event(
    *,
    job_id: UUID,
    repository_id: UUID,
    state: str,
    progress_pct: int,
    files_discovered: int = 0,
    files_scanned: int = 0,
    message: str = "",
    error_message: str | None = None,
    redis_client: Any | None = None,
) -> str | None:
    """Append an ordered, sequenced progress event to Redis Stream `job:events:{job_id}`."""
    event_id = f"evt_{uuid4().hex[:16]}"
    timestamp = datetime.now(UTC).isoformat().replace("+00:00", "Z")

    client = redis_client or _get_redis()
    close_after = redis_client is None
    try:
        seq_key = _seq_key(job_id)
        sequence = int(client.incr(seq_key))
        client.expire(seq_key, JOB_STREAM_TTL_SECONDS)

        payload = {
            "event_id": event_id,
            "sequence": str(sequence),
            "job_id": str(job_id),
            "repository_id": str(repository_id),
            "state": state,
            "progress_pct": str(progress_pct),
            "files_discovered": str(files_discovered),
            "files_scanned": str(files_scanned),
            "message": message,
            "error_message": error_message or "",
            "timestamp": timestamp,
        }

        key = _stream_key(job_id)
        stream_id = client.xadd(key, payload, maxlen=200, approximate=True)
        client.expire(key, JOB_STREAM_TTL_SECONDS)
        return str(stream_id)
    except Exception as exc:
        _next_fallback_sequence(job_id)
        logger.debug("Unable to publish job event to Redis: %s", exc.__class__.__name__)
        return None
    finally:
        if close_after and hasattr(client, "close"):
            client.close()


def request_job_cancel(job_id: UUID, *, redis_client: Any | None = None) -> None:
    """Set cooperative cancellation flag in Redis so the running Celery worker aborts cleanly."""
    client = redis_client or _get_redis()
    close_after = redis_client is None
    try:
        client.set(_cancel_key(job_id), "1", ex=JOB_CANCEL_TTL_SECONDS)
    except Exception as exc:
        logger.debug("Unable to write cancel flag to Redis: %s", exc.__class__.__name__)
    finally:
        if close_after and hasattr(client, "close"):
            client.close()


def clear_job_cancel(job_id: UUID, *, redis_client: Any | None = None) -> None:
    client = redis_client or _get_redis()
    close_after = redis_client is None
    try:
        client.delete(_cancel_key(job_id))
    except Exception:
        pass
    finally:
        if close_after and hasattr(client, "close"):
            client.close()


def is_job_cancelled_in_redis(job_id: UUID, *, redis_client: Any | None = None) -> bool:
    client = redis_client or _get_redis()
    close_after = redis_client is None
    try:
        return bool(client.get(_cancel_key(job_id)))
    except Exception:
        return False
    finally:
        if close_after and hasattr(client, "close"):
            client.close()


def read_job_stream_events(
    job_id: UUID,
    *,
    last_id: str = "0-0",
    block_ms: int = 1000,
    redis_client: Any | None = None,
) -> list[tuple[str, dict[str, Any]]]:
    """Read new sequenced job events from Redis Streams starting after `last_id`."""
    client = redis_client or _get_redis()
    close_after = redis_client is None
    try:
        response = client.xread({_stream_key(job_id): last_id}, count=50, block=block_ms)
        if not response:
            return []
        entries: list[tuple[str, dict[str, Any]]] = []
        for _stream_name, messages in response:
            for msg_id, fields in messages:
                stream_id = str(msg_id)
                entries.append(
                    (
                        stream_id,
                        {
                            "event_id": fields.get("event_id") or stream_id,
                            "sequence": int(fields.get("sequence", 0)),
                            "job_id": fields.get("job_id"),
                            "repository_id": fields.get("repository_id"),
                            "state": fields.get("state"),
                            "progress_pct": int(fields.get("progress_pct", 0)),
                            "files_discovered": int(fields.get("files_discovered", 0)),
                            "files_scanned": int(fields.get("files_scanned", 0)),
                            "message": fields.get("message", ""),
                            "error_message": fields.get("error_message") or None,
                            "timestamp": fields.get("timestamp"),
                        },
                    )
                )
        return entries
    except Exception:
        return []
    finally:
        if close_after and hasattr(client, "close"):
            client.close()


def format_sse_event(*, event: str, data: dict[str, Any], event_id: str | None = None) -> str:
    """Format a Server-Sent Events frame cleanly."""
    lines: list[str] = []
    if event_id:
        lines.append(f"id: {event_id}")
    lines.append(f"event: {event}")
    lines.append(f"data: {json.dumps(data)}")
    return "\n".join(lines) + "\n\n"
