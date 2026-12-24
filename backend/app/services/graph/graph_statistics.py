"""Repository-level graph statistics calculator and Redis cache helpers."""

from __future__ import annotations

import json
import logging
from collections import Counter
from typing import Any
from uuid import UUID

import redis

from app.core.config import get_settings
from app.models.graph import GraphNodeType, GraphRelationshipType
from app.schemas.graph import GraphStatistics
from app.services.graph.graph_types import BuiltGraphResult

logger = logging.getLogger(__name__)

_graph_redis_override: Any | None = None


def set_graph_redis_override(client: Any | None) -> None:
    """Allow unit/integration tests to inject an in-memory Redis client."""
    global _graph_redis_override
    _graph_redis_override = client


def _get_redis() -> Any:
    if _graph_redis_override is not None:
        return _graph_redis_override
    cfg = get_settings()
    return redis.Redis.from_url(
        cfg.redis_url,
        socket_connect_timeout=1.0,
        socket_timeout=1.0,
        decode_responses=True,
    )


def _stats_cache_key(repository_id: UUID) -> str:
    return f"graph:stats:{repository_id}"


def compute_graph_statistics(
    built: BuiltGraphResult,
    *,
    build_duration_ms: int,
    graph_version: str,
) -> GraphStatistics:
    """Compute exact, non-fabricated statistics directly from the built MultiDiGraph."""
    node_counts = Counter(n.node_type for n in built.nodes.values())
    edge_counts = Counter(e.relation_type for e in built.edges.values())

    return GraphStatistics(
        total_nodes=len(built.nodes),
        total_edges=len(built.edges),
        files_count=node_counts.get(GraphNodeType.FILE, 0),
        modules_count=node_counts.get(GraphNodeType.MODULE, 0),
        classes_count=node_counts.get(GraphNodeType.CLASS, 0),
        functions_count=node_counts.get(GraphNodeType.FUNCTION, 0),
        methods_count=node_counts.get(GraphNodeType.METHOD, 0),
        interfaces_count=node_counts.get(GraphNodeType.INTERFACE, 0),
        types_count=node_counts.get(GraphNodeType.TYPE, 0),
        contains_edges=edge_counts.get(GraphRelationshipType.CONTAINS, 0),
        defines_edges=edge_counts.get(GraphRelationshipType.DEFINES, 0),
        import_edges=edge_counts.get(GraphRelationshipType.IMPORTS, 0),
        export_edges=edge_counts.get(GraphRelationshipType.EXPORTS, 0),
        call_edges=edge_counts.get(GraphRelationshipType.CALLS, 0),
        inheritance_edges=edge_counts.get(GraphRelationshipType.INHERITS, 0),
        reference_edges=edge_counts.get(GraphRelationshipType.REFERENCES, 0),
        unresolved_relationships=built.unresolved_count,
        build_duration_ms=max(0, int(build_duration_ms)),
        graph_version=graph_version,
    )


def cache_graph_statistics(repository_id: UUID, stats: GraphStatistics) -> None:
    """Cache active graph statistics in Redis (best-effort)."""
    client = _get_redis()
    close_after = _graph_redis_override is None
    try:
        ttl = get_settings().graph_stats_cache_ttl_seconds
        client.set(_stats_cache_key(repository_id), stats.model_dump_json(), ex=ttl)
    except Exception as exc:
        logger.debug("Graph stats cache write skipped: %s", exc.__class__.__name__)
    finally:
        if close_after and hasattr(client, "close"):
            client.close()


def get_cached_graph_statistics(repository_id: UUID) -> GraphStatistics | None:
    """Read cached active graph statistics from Redis if available."""
    client = _get_redis()
    close_after = _graph_redis_override is None
    try:
        raw = client.get(_stats_cache_key(repository_id))
        if not raw:
            return None
        return GraphStatistics.model_validate(json.loads(raw))
    except Exception:
        return None
    finally:
        if close_after and hasattr(client, "close"):
            client.close()


def invalidate_graph_statistics_cache(repository_id: UUID) -> None:
    """Invalidate cached repository graph statistics on version publish or deletion."""
    client = _get_redis()
    close_after = _graph_redis_override is None
    try:
        client.delete(_stats_cache_key(repository_id))
    except Exception:
        pass
    finally:
        if close_after and hasattr(client, "close"):
            client.close()
