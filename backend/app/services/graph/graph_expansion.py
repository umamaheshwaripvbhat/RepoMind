"""Graph-Enhanced RAG expansion integrated cleanly with Stage 4 retrieval & Stage 5 chat.

Guarantees:
- Never invents vector similarity or BM25 scores for graph-discovered chunks.
- Every expanded chunk maps back to a real indexed `CodeChunk` row (never cites raw graph nodes).
- Deduplicates strictly by `chunk_id` and enforces bounded traversal limits.
- Degrades gracefully (`unavailable`, `stale`, `no_additional_context`, `failed_fallback`)
  without ever failing the chat run when optional graph expansion cannot run.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.models.graph import GraphNode, GraphNodeType, GraphRelationshipType
from app.models.parsing import CodeChunk
from app.models.repository import Repository, RepositoryFile
from app.schemas.graph import (
    GraphExpandedChunkInfo,
    GraphExpansionRequest,
    GraphExpansionResponse,
    GraphExpansionStatus,
    GraphTraversalDirection,
)
from app.schemas.indexing import RetrievedCodeChunk
from app.services.graph.graph_storage import to_edge_schema, to_node_schema
from app.services.graph.graph_traversal import TraversalResult, traverse_neighborhood
from app.services.graph.graph_versioning import (
    compute_repository_source_revision,
    get_compatible_published_graph_version,
)

logger = logging.getLogger(__name__)

_DEFAULT_RAG_RELATIONS: tuple[GraphRelationshipType, ...] = (
    GraphRelationshipType.CALLS,
    GraphRelationshipType.IMPORTS,
    GraphRelationshipType.INHERITS,
    GraphRelationshipType.REFERENCES,
    GraphRelationshipType.CONTAINS,
    GraphRelationshipType.DEFINES,
)


@dataclass(slots=True)
class GraphRAGExpansionOutcome:
    merged_chunks: list[RetrievedCodeChunk]
    original_chunk_count: int
    graph_expanded_chunk_count: int
    status: GraphExpansionStatus
    graph_version_used: str | None = None
    traversal_latency_ms: float = 0.0
    nodes_visited: int = 0
    edges_traversed: int = 0
    warnings: list[str] = field(default_factory=list)
    expanded_chunk_infos: list[GraphExpandedChunkInfo] = field(default_factory=list)
    provenance_by_chunk_id: dict[str, dict[str, Any]] = field(default_factory=dict)


def identify_seed_nodes_for_chunks(
    db: Session,
    *,
    repository_id: UUID,
    workspace_id: UUID,
    graph_version_id: UUID,
    chunks: Sequence[RetrievedCodeChunk | CodeChunk],
) -> list[str]:
    """Map retrieved code chunks to graph seed nodes using multi-signal identity.

    Uses repository_id, symbol_ids, file_id/file_path, symbol_name, and line ranges
    rather than relying on symbol names alone.
    """
    if not chunks:
        return []

    symbol_ids: set[UUID] = set()
    file_ids: set[UUID] = set()
    file_paths: set[str] = set()

    for ch in chunks:
        file_ids.add(ch.file_id)
        file_paths.add(ch.file_path)
        if isinstance(ch, RetrievedCodeChunk):
            for sid in ch.symbol_ids:
                symbol_ids.add(sid)
        else:
            if ch.symbol_id:
                symbol_ids.add(ch.symbol_id)
            for sid_str in ch.symbol_ids or []:
                try:
                    symbol_ids.add(UUID(str(sid_str)))
                except ValueError:
                    pass

    # Batch load candidate nodes for the matched files and symbol IDs (zero N+1 queries)
    cand_nodes = list(
        db.scalars(
            select(GraphNode).where(
                GraphNode.repository_id == repository_id,
                GraphNode.workspace_id == workspace_id,
                GraphNode.graph_version_id == graph_version_id,
                (
                    GraphNode.file_path.in_(list(file_paths))
                    | GraphNode.file_id.in_(list(file_ids))
                    | (GraphNode.symbol_id.in_(list(symbol_ids)) if symbol_ids else False)
                ),
            )
        ).all()
    )

    by_symbol_id: dict[UUID, GraphNode] = {
        n.symbol_id: n for n in cand_nodes if n.symbol_id is not None
    }
    by_file_path: dict[str, list[GraphNode]] = {}
    for n in cand_nodes:
        if n.file_path:
            by_file_path.setdefault(n.file_path, []).append(n)

    matched_ids: list[str] = []
    seen: set[str] = set()

    def _add(nid: str) -> None:
        if nid not in seen:
            seen.add(nid)
            matched_ids.append(nid)

    for ch in chunks:
        found_symbol_match = False

        # 1. Exact Stage 3 symbol_id match (strongest identity)
        ch_sym_ids: list[UUID] = []
        if isinstance(ch, RetrievedCodeChunk):
            ch_sym_ids = list(ch.symbol_ids)
        else:
            if ch.symbol_id:
                ch_sym_ids.append(ch.symbol_id)
            for sid_str in ch.symbol_ids or []:
                try:
                    ch_sym_ids.append(UUID(str(sid_str)))
                except ValueError:
                    pass

        for sid in ch_sym_ids:
            node = by_symbol_id.get(sid)
            if node is not None:
                _add(node.node_id)
                found_symbol_match = True

        # 2. File path + overlapping source line range + symbol name match
        if not found_symbol_match:
            f_nodes = by_file_path.get(ch.file_path, [])
            for node in f_nodes:
                if node.node_type == GraphNodeType.FILE.value:
                    continue
                if (
                    node.start_line is not None
                    and node.end_line is not None
                    and node.start_line <= ch.end_line
                    and node.end_line >= ch.start_line
                ):
                    if not ch.symbol_name or node.name == ch.symbol_name:
                        _add(node.node_id)
                        found_symbol_match = True

        # 3. Fallback to exact file node for module-level/import chunks
        if not found_symbol_match:
            for node in by_file_path.get(ch.file_path, []):
                if node.node_type == GraphNodeType.FILE.value:
                    _add(node.node_id)
                    break

    return matched_ids[:30]


def map_graph_nodes_to_indexed_chunks(
    db: Session,
    *,
    repository: Repository,
    traversal: TraversalResult,
    seed_node_ids: set[str],
    existing_chunk_ids: set[UUID],
    graph_version_key: str,
    max_expanded_chunks: int,
    allowed_languages: Sequence[str] | None = None,
    allowed_branch: str | None = None,
    path_prefix: str | None = None,
) -> tuple[list[RetrievedCodeChunk], list[GraphExpandedChunkInfo], dict[str, dict[str, Any]]]:
    """Map discovered non-seed graph nodes back to actual indexed `CodeChunk` rows."""
    candidate_nodes = [
        node
        for nid, node in traversal.nodes.items()
        if nid not in seed_node_ids
        and node.node_type not in (GraphNodeType.REPOSITORY.value, GraphNodeType.MODULE.value)
        and node.file_path is not None
    ]
    if not candidate_nodes:
        return [], [], {}

    # Rank candidate nodes deterministically by hop-decayed expansion score
    candidate_nodes.sort(
        key=lambda n: (
            -(
                traversal.step_by_node_id[n.node_id].score
                if n.node_id in traversal.step_by_node_id
                else 0.0
            ),
            traversal.depth_by_node_id.get(n.node_id, 99),
            n.qualified_name,
        )
    )

    cand_file_paths = sorted({n.file_path for n in candidate_nodes if n.file_path})
    # Exclude secret-excluded files defensively
    excluded_paths = set(
        db.scalars(
            select(RepositoryFile.file_path).where(
                RepositoryFile.repository_id == repository.id,
                RepositoryFile.file_path.in_(cand_file_paths),
                RepositoryFile.is_excluded.is_(True),
            )
        ).all()
    )

    chunk_stmt = select(CodeChunk).where(
        CodeChunk.repository_id == repository.id,
        CodeChunk.workspace_id == repository.workspace_id,
        CodeChunk.file_path.in_(cand_file_paths),
    )
    if repository.current_index_version:
        chunk_stmt = chunk_stmt.where(
            CodeChunk.index_version == repository.current_index_version
        )
    if allowed_branch:
        chunk_stmt = chunk_stmt.where(CodeChunk.branch == allowed_branch)
    if allowed_languages:
        chunk_stmt = chunk_stmt.where(CodeChunk.language.in_(list(allowed_languages)))

    chunk_rows = list(db.scalars(chunk_stmt.order_by(CodeChunk.start_line.asc())).all())
    chunks_by_symbol_id: dict[UUID, list[CodeChunk]] = {}
    chunks_by_file: dict[str, list[CodeChunk]] = {}
    for ch in chunk_rows:
        if ch.file_path in excluded_paths:
            continue
        if path_prefix and not ch.file_path.startswith(path_prefix.lstrip("/")):
            continue
        chunks_by_file.setdefault(ch.file_path, []).append(ch)
        if ch.symbol_id:
            chunks_by_symbol_id.setdefault(ch.symbol_id, []).append(ch)
        for sid_str in ch.symbol_ids or []:
            try:
                chunks_by_symbol_id.setdefault(UUID(str(sid_str)), []).append(ch)
            except ValueError:
                pass

    selected_chunks: list[RetrievedCodeChunk] = []
    expanded_infos: list[GraphExpandedChunkInfo] = []
    provenance_by_chunk_id: dict[str, dict[str, Any]] = {}
    used_chunk_ids = set(existing_chunk_ids)

    for node in candidate_nodes:
        if len(selected_chunks) >= max_expanded_chunks:
            break

        matched_chunk: CodeChunk | None = None
        if node.symbol_id and node.symbol_id in chunks_by_symbol_id:
            for ch in chunks_by_symbol_id[node.symbol_id]:
                if ch.id not in used_chunk_ids:
                    matched_chunk = ch
                    break

        if matched_chunk is None and node.file_path:
            f_chunks = chunks_by_file.get(node.file_path, [])
            if node.start_line is not None and node.end_line is not None:
                for ch in f_chunks:
                    if (
                        ch.id not in used_chunk_ids
                        and ch.start_line <= node.end_line
                        and ch.end_line >= node.start_line
                    ):
                        matched_chunk = ch
                        break
            if matched_chunk is None and f_chunks:
                for ch in f_chunks:
                    if ch.id not in used_chunk_ids:
                        matched_chunk = ch
                        break

        if matched_chunk is None:
            continue

        used_chunk_ids.add(matched_chunk.id)
        step = traversal.step_by_node_id[node.node_id]
        path_labels = [
            traversal.nodes[nid].qualified_name if nid in traversal.nodes else nid
            for nid in step.path_node_ids
        ]

        # NEVER fabricate dense_score, bm25_score, rrf_score, or rerank_score!
        parsed_sids: list[UUID] = []
        for s in matched_chunk.symbol_ids or []:
            try:
                parsed_sids.append(UUID(str(s)))
            except ValueError:
                pass

        retrieved = RetrievedCodeChunk(
            chunk_id=matched_chunk.id,
            file_id=matched_chunk.file_id,
            file_path=matched_chunk.file_path,
            language=matched_chunk.language,
            symbol_name=matched_chunk.symbol_name,
            start_line=matched_chunk.start_line,
            end_line=matched_chunk.end_line,
            content=matched_chunk.content,
            rank=len(existing_chunk_ids) + len(selected_chunks) + 1,
            retrieval_sources=[],  # Graph-only chunk; NOT directly retrieved by vector or bm25
            dense_score=None,
            bm25_score=None,
            rrf_score=None,
            rerank_score=None,
            branch=matched_chunk.branch,
            chunk_type=matched_chunk.chunk_type,
            symbol_ids=parsed_sids,
            parent_symbol=matched_chunk.parent_symbol,
            token_count=matched_chunk.token_count,
            citation_location=(
                f"{matched_chunk.file_path}:L{matched_chunk.start_line}-L{matched_chunk.end_line}"
            ),
            contains_redacted_secrets=matched_chunk.contains_redacted_secrets,
            vector_rank=None,
            bm25_rank=None,
        )
        selected_chunks.append(retrieved)

        info = GraphExpandedChunkInfo(
            chunk_id=matched_chunk.id,
            file_id=matched_chunk.file_id,
            file_path=matched_chunk.file_path,
            language=matched_chunk.language,
            symbol_name=matched_chunk.symbol_name,
            start_line=matched_chunk.start_line,
            end_line=matched_chunk.end_line,
            seed_node_id=step.seed_node_id,
            matched_node_id=node.node_id,
            matched_node_name=node.name,
            matched_node_type=GraphNodeType(node.node_type),
            traversal_depth=step.depth,
            relationship_types=list(step.relation_types),
            relationship_path=path_labels,
            graph_version=graph_version_key,
            expansion_score=step.score,
        )
        expanded_infos.append(info)
        provenance_by_chunk_id[str(matched_chunk.id)] = {
            "source": "graph_expansion",
            "seed_node_id": step.seed_node_id,
            "matched_node_id": node.node_id,
            "traversal_depth": step.depth,
            "relationship_types": [rt.value for rt in step.relation_types],
            "relationship_path": path_labels,
            "graph_version": graph_version_key,
            "expansion_score": step.score,
        }

    return selected_chunks, expanded_infos, provenance_by_chunk_id


def expand_retrieved_chunks_with_graph(
    db: Session,
    *,
    repository: Repository,
    retrieved_chunks: Sequence[RetrievedCodeChunk],
    enable_graph_expansion: bool,
    max_depth: int | None = None,
    max_nodes: int | None = None,
    max_expanded_chunks: int | None = None,
    allowed_languages: Sequence[str] | None = None,
    allowed_branch: str | None = None,
    path_prefix: str | None = None,
    settings: Settings | None = None,
) -> GraphRAGExpansionOutcome:
    """Optionally expand Stage 4 retrieved chunks with bounded architecture graph neighbors."""
    base_list = list(retrieved_chunks)
    if not enable_graph_expansion:
        return GraphRAGExpansionOutcome(
            merged_chunks=base_list,
            original_chunk_count=len(base_list),
            graph_expanded_chunk_count=0,
            status="disabled",
        )

    cfg = settings or get_settings()
    t0 = time.perf_counter()
    try:
        files = list(
            db.scalars(
                select(RepositoryFile).where(
                    RepositoryFile.repository_id == repository.id,
                    RepositoryFile.is_excluded.is_(False),
                )
            ).all()
        )
        current_rev = compute_repository_source_revision(repository, files)
        version, is_stale, stale_reason = get_compatible_published_graph_version(
            db, repository=repository, current_source_revision=current_rev
        )
        if version is None:
            return GraphRAGExpansionOutcome(
                merged_chunks=base_list,
                original_chunk_count=len(base_list),
                graph_expanded_chunk_count=0,
                status="unavailable",
                traversal_latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                warnings=[
                    "Architecture graph has not been built for this repository yet; "
                    "using standard retrieval results."
                ],
            )
        if is_stale:
            return GraphRAGExpansionOutcome(
                merged_chunks=base_list,
                original_chunk_count=len(base_list),
                graph_expanded_chunk_count=0,
                status="stale",
                graph_version_used=version.version_key,
                traversal_latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                warnings=[
                    f"Skipped graph expansion because graph data is stale: {stale_reason}"
                ],
            )

        seed_node_ids = identify_seed_nodes_for_chunks(
            db,
            repository_id=repository.id,
            workspace_id=repository.workspace_id,
            graph_version_id=version.id,
            chunks=base_list,
        )
        if not seed_node_ids:
            return GraphRAGExpansionOutcome(
                merged_chunks=base_list,
                original_chunk_count=len(base_list),
                graph_expanded_chunk_count=0,
                status="no_additional_context",
                graph_version_used=version.version_key,
                traversal_latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                warnings=["No graph seed nodes matched the retrieved code chunks."],
            )

        eff_depth = min(max_depth or cfg.graph_default_max_depth, cfg.graph_max_allowed_depth)
        eff_nodes = min(max_nodes or cfg.graph_default_max_nodes, cfg.graph_max_allowed_nodes)
        eff_chunks = min(
            max_expanded_chunks or cfg.graph_default_max_expanded_chunks,
            cfg.graph_max_allowed_expanded_chunks,
        )

        traversal = traverse_neighborhood(
            db,
            repository_id=repository.id,
            workspace_id=repository.workspace_id,
            graph_version_id=version.id,
            seed_node_ids=seed_node_ids,
            direction="both",
            max_depth=eff_depth,
            max_nodes=eff_nodes,
            relation_types=_DEFAULT_RAG_RELATIONS,
            min_confidence=0.45,
        )

        existing_ids = {c.chunk_id for c in base_list}
        expanded_chunks, expanded_infos, provenance = map_graph_nodes_to_indexed_chunks(
            db,
            repository=repository,
            traversal=traversal,
            seed_node_ids=set(seed_node_ids),
            existing_chunk_ids=existing_ids,
            graph_version_key=version.version_key,
            max_expanded_chunks=eff_chunks,
            allowed_languages=allowed_languages,
            allowed_branch=allowed_branch,
            path_prefix=path_prefix,
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        if not expanded_chunks:
            return GraphRAGExpansionOutcome(
                merged_chunks=base_list,
                original_chunk_count=len(base_list),
                graph_expanded_chunk_count=0,
                status="no_additional_context",
                graph_version_used=version.version_key,
                traversal_latency_ms=elapsed_ms,
                nodes_visited=traversal.nodes_visited,
                edges_traversed=traversal.edges_traversed,
            )

        # Merge original Stage 4 chunks first (preserving exact ranks & scores), then expanded
        merged = [*base_list, *expanded_chunks]
        return GraphRAGExpansionOutcome(
            merged_chunks=merged,
            original_chunk_count=len(base_list),
            graph_expanded_chunk_count=len(expanded_chunks),
            status="applied",
            graph_version_used=version.version_key,
            traversal_latency_ms=elapsed_ms,
            nodes_visited=traversal.nodes_visited,
            edges_traversed=traversal.edges_traversed,
            expanded_chunk_infos=expanded_infos,
            provenance_by_chunk_id=provenance,
        )
    except Exception as exc:
        logger.warning(
            "Optional graph expansion failed safely; preserving standard retrieval: %s",
            exc.__class__.__name__,
        )
        return GraphRAGExpansionOutcome(
            merged_chunks=base_list,
            original_chunk_count=len(base_list),
            graph_expanded_chunk_count=0,
            status="failed_fallback",
            traversal_latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            warnings=[
                "Optional graph expansion failed; standard retrieval results were preserved."
            ],
        )


def execute_graph_expansion_api(
    db: Session,
    *,
    repository: Repository,
    payload: GraphExpansionRequest,
    settings: Settings | None = None,
) -> GraphExpansionResponse:
    """Bounded graph expansion API (`POST /api/v1/repos/{repository_id}/graph/expand`)."""
    cfg = settings or get_settings()
    t0 = time.perf_counter()

    files = list(
        db.scalars(
            select(RepositoryFile).where(
                RepositoryFile.repository_id == repository.id,
                RepositoryFile.is_excluded.is_(False),
            )
        ).all()
    )
    current_rev = compute_repository_source_revision(repository, files)
    version, is_stale, stale_reason = get_compatible_published_graph_version(
        db, repository=repository, current_source_revision=current_rev
    )
    if version is None:
        return GraphExpansionResponse(
            repository_id=repository.id,
            graph_version=None,
            status="unavailable",
            warnings=["No published architecture graph exists for this repository yet."],
            traversal_latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
        )
    if is_stale:
        return GraphExpansionResponse(
            repository_id=repository.id,
            graph_version=version.version_key,
            status="stale",
            warnings=[stale_reason or "Active graph version does not match current revision."],
            traversal_latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
        )

    seed_node_ids = list(payload.seed_node_ids)
    seed_chunk_ids = set(payload.seed_chunk_ids)
    if payload.seed_chunk_ids:
        chunk_rows = list(
            db.scalars(
                select(CodeChunk).where(
                    CodeChunk.repository_id == repository.id,
                    CodeChunk.workspace_id == repository.workspace_id,
                    CodeChunk.id.in_(list(payload.seed_chunk_ids)),
                )
            ).all()
        )
        seed_node_ids.extend(
            identify_seed_nodes_for_chunks(
                db,
                repository_id=repository.id,
                workspace_id=repository.workspace_id,
                graph_version_id=version.id,
                chunks=chunk_rows,
            )
        )

    unique_seeds = sorted(set(seed_node_ids))[:30]
    if not unique_seeds:
        return GraphExpansionResponse(
            repository_id=repository.id,
            graph_version=version.version_key,
            status="no_additional_context",
            warnings=["No valid graph seed nodes matched the supplied seed IDs."],
            traversal_latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
        )

    eff_depth = min(payload.max_depth, cfg.graph_max_allowed_depth)
    eff_nodes = min(payload.max_nodes, cfg.graph_max_allowed_nodes)
    eff_chunks = min(payload.max_expanded_chunks, cfg.graph_max_allowed_expanded_chunks)
    direction: GraphTraversalDirection = payload.direction

    traversal = traverse_neighborhood(
        db,
        repository_id=repository.id,
        workspace_id=repository.workspace_id,
        graph_version_id=version.id,
        seed_node_ids=unique_seeds,
        direction=direction,
        max_depth=eff_depth,
        max_nodes=eff_nodes,
        relation_types=payload.relation_types,
        min_confidence=payload.min_confidence,
    )
    _, expanded_infos, _ = map_graph_nodes_to_indexed_chunks(
        db,
        repository=repository,
        traversal=traversal,
        seed_node_ids=set(unique_seeds),
        existing_chunk_ids=seed_chunk_ids,
        graph_version_key=version.version_key,
        max_expanded_chunks=eff_chunks,
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    expanded_nodes = [
        to_node_schema(n)
        for nid, n in traversal.nodes.items()
        if nid not in set(unique_seeds)
    ]
    return GraphExpansionResponse(
        repository_id=repository.id,
        graph_version=version.version_key,
        status="applied" if (expanded_nodes or expanded_infos) else "no_additional_context",
        seed_node_ids=unique_seeds,
        nodes_visited=traversal.nodes_visited,
        edges_traversed=traversal.edges_traversed,
        traversal_latency_ms=elapsed_ms,
        expanded_nodes=expanded_nodes,
        traversed_edges=[to_edge_schema(e) for e in traversal.edges],
        expanded_chunks=expanded_infos,
    )
