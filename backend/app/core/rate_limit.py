"""Redis-backed fixed-window rate limiter for authentication endpoints.

Protects /api/v1/auth/register and /api/v1/auth/login against credential stuffing
and automated registration abuse.
"""

import logging
from typing import Protocol

import redis
from fastapi import Request, status

from app.core.config import get_settings
from app.core.exceptions import APIError

logger = logging.getLogger(__name__)


class RedisLike(Protocol):
    def incr(self, name: str) -> int: ...
    def expire(self, name: str, time: int) -> bool: ...
    def ttl(self, name: str) -> int: ...


class RateLimiter:
    """Fixed-window counter backed by Redis (with injectable client for tests)."""

    def __init__(self, client: RedisLike | None = None) -> None:
        self._client = client

    def _get_client(self) -> RedisLike:
        if self._client is not None:
            return self._client
        settings = get_settings()
        return redis.Redis.from_url(
            settings.redis_url,
            socket_connect_timeout=1.5,
            socket_timeout=1.5,
            decode_responses=True,
        )

    def check(self, *, bucket: str, identifier: str, limit: int, window_seconds: int = 60) -> None:
        key = f"ratelimit:{bucket}:{identifier}"
        client = self._get_client()
        close_after = self._client is None
        try:
            count = int(client.incr(key))
            if count == 1:
                client.expire(key, window_seconds)
            if count > limit:
                retry_after = max(1, int(client.ttl(key)))
                raise APIError(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    code="RATE_LIMIT_EXCEEDED",
                    message="Too many requests. Please wait before trying again.",
                    details={"retry_after_seconds": retry_after, "bucket": bucket},
                    headers={"Retry-After": str(retry_after)},
                )
        except APIError:
            raise
        except Exception as exc:
            # In local development without Redis running, log rather than crashing tests;
            # in production, fail closed to protect auth endpoints.
            settings = get_settings()
            logger.warning(
                "Rate limiter Redis check failed (%s): %s",
                bucket,
                exc.__class__.__name__,
            )
            if settings.app_env == "production":
                raise APIError(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    code="RATE_LIMITER_UNAVAILABLE",
                    message="Authentication rate limiting service is temporarily unavailable.",
                ) from exc
        finally:
            if close_after and hasattr(client, "close"):
                client.close()


default_rate_limiter = RateLimiter()


def get_client_ip(request: Request) -> str:
    """Resolve caller IP safely from X-Forwarded-For or socket client."""
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"
