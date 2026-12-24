"""Stage 3 ORM models: CodeSymbol, CodeChunk, FileImport, SymbolRelationship, ParsingJobMetadata."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _utcnow() -> datetime:
    return datetime.now(UTC)


JSONVariant = JSON().with_variant(JSONB(), "postgresql")


class EmbeddingVector(TypeDecorator):
    """Portable pgvector VECTOR(dim) column on PostgreSQL, JSON float list on SQLite tests."""

    impl = JSON
    cache_ok = True
    comparator_factory = Vector.comparator_factory

    def __init__(self, dim: int = 384) -> None:
        super().__init__()
        self.dim = dim

    def load_dialect_impl(self, dialect):  # type: ignore[no-untyped-def]
        if dialect.name == "postgresql":
            return dialect.type_descriptor(Vector(self.dim))
        return dialect.type_descriptor(JSON())

    def process_bind_param(self, value, dialect):  # type: ignore[no-untyped-def]
        if value is None:
            return None
        vec = [float(x) for x in value]
        if len(vec) != self.dim:
            raise ValueError(f"Expected {self.dim}-dim embedding vector, got {len(vec)}.")
        return vec

    def process_result_value(self, value, dialect):  # type: ignore[no-untyped-def]
        if value is None:
            return None
        if isinstance(value, list):
            return [float(x) for x in value]
        if hasattr(value, "tolist"):
            return [float(x) for x in value.tolist()]
        return [float(x) for x in value]


class SymbolType(StrEnum):
    FUNCTION = "function"
    CLASS = "class"
    METHOD = "method"
    INTERFACE = "interface"
    TYPE = "type"
    ENUM = "enum"
    PROPERTY = "property"
    MODULE = "module"


class CodeSymbol(Base):
    """Structured AST symbol extracted by Tree-sitter with 1-based inclusive coordinates."""

    __tablename__ = "code_symbols"
    __table_args__ = (
        Index("ix_code_symbols_repo_version", "repository_id", "index_version"),
        Index("ix_code_symbols_file_line", "file_id", "start_line"),
        Index("ix_code_symbols_repo_name", "repository_id", "symbol_name"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    repository_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    file_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repository_files.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    index_version: Mapped[str] = mapped_column(String(64), nullable=False)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    symbol_name: Mapped[str] = mapped_column(String(255), nullable=False)
    qualified_name: Mapped[str] = mapped_column(String(512), nullable=False)
    symbol_type: Mapped[str] = mapped_column(String(40), nullable=False)
    language: Mapped[str] = mapped_column(String(40), nullable=False)
    parent_symbol_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("code_symbols.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    start_line: Mapped[int] = mapped_column(Integer, nullable=False)
    end_line: Mapped[int] = mapped_column(Integer, nullable=False)
    start_column: Mapped[int] = mapped_column(Integer, nullable=False)
    end_column: Mapped[int] = mapped_column(Integer, nullable=False)
    start_byte: Mapped[int] = mapped_column(Integer, nullable=False)
    end_byte: Mapped[int] = mapped_column(Integer, nullable=False)
    signature: Mapped[str] = mapped_column(Text, nullable=False)
    parameters: Mapped[list[str]] = mapped_column(JSONVariant, nullable=False, default=list)
    docstring: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_exported: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )


class CodeChunk(Base):
    """AST-aware or fallback code chunk ready for Stage 4 embedding and Stage 5 BM25 indexing."""

    __tablename__ = "code_chunks"
    __table_args__ = (
        UniqueConstraint(
            "repository_id",
            "index_version",
            "file_path",
            "start_line",
            "end_line",
            "content_hash",
            name="uq_code_chunks_dedup",
        ),
        Index("ix_code_chunks_repo_version", "repository_id", "index_version"),
        Index("ix_code_chunks_repo_branch_lang", "repository_id", "branch", "language"),
        Index("ix_code_chunks_file_order", "file_id", "chunk_index"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    repository_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    file_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repository_files.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    symbol_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("code_symbols.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    symbol_ids: Mapped[list[str]] = mapped_column(JSONVariant, nullable=False, default=list)
    index_version: Mapped[str] = mapped_column(String(64), nullable=False)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    branch: Mapped[str] = mapped_column(String(100), nullable=False, default="main")
    language: Mapped[str] = mapped_column(String(40), nullable=False)
    chunk_type: Mapped[str] = mapped_column(String(40), nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    symbol_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    parent_symbol: Mapped[str | None] = mapped_column(String(255), nullable=True)
    start_line: Mapped[int] = mapped_column(Integer, nullable=False)
    end_line: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    embedding_text: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    contains_redacted_secrets: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    embedding: Mapped[list[float] | None] = mapped_column(EmbeddingVector(384), nullable=True)
    embedding_text_hash: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String(150), nullable=True)
    embedding_model_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    embedding_dim: Mapped[int | None] = mapped_column(Integer, nullable=True)
    vector_index_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    embedded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONVariant, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )


class FileImport(Base):
    """Static import / re-export statement extracted from Python, JavaScript, or TypeScript."""

    __tablename__ = "file_imports"
    __table_args__ = (
        Index("ix_file_imports_repo_version", "repository_id", "index_version"),
        Index("ix_file_imports_file_line", "file_id", "line_number"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    repository_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    file_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repository_files.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    index_version: Mapped[str] = mapped_column(String(64), nullable=False)
    source_module: Mapped[str] = mapped_column(Text, nullable=False)
    imported_names: Mapped[list[str]] = mapped_column(JSONVariant, nullable=False, default=list)
    alias: Mapped[str | None] = mapped_column(String(120), nullable=True)
    import_kind: Mapped[str] = mapped_column(String(30), nullable=False)
    is_relative: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    line_number: Mapped[int] = mapped_column(Integer, nullable=False)
    raw_statement: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )


class SymbolRelationship(Base):
    """Static symbol relationships (inheritance, interfaces, methods, nested functions, exports)."""

    __tablename__ = "symbol_relationships"
    __table_args__ = (
        Index("ix_symbol_relationships_repo_version", "repository_id", "index_version"),
        Index("ix_symbol_relationships_source", "source_symbol_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    repository_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    file_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repository_files.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    index_version: Mapped[str] = mapped_column(String(64), nullable=False)
    source_symbol_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("code_symbols.id", ondelete="CASCADE"),
        nullable=False,
    )
    target_symbol_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("code_symbols.id", ondelete="SET NULL"),
        nullable=True,
    )
    target_name: Mapped[str] = mapped_column(String(255), nullable=False)
    relationship_type: Mapped[str] = mapped_column(String(40), nullable=False)
    resolution_status: Mapped[str] = mapped_column(
        String(30), nullable=False, default="static_verified"
    )
    line_number: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )


class ParsingJobMetadata(Base):
    """Summary counters and graceful per-file syntax error log for each Stage 3 parsing run."""

    __tablename__ = "parsing_job_metadata"
    __table_args__ = (
        Index("ix_parsing_job_meta_repo_version", "repository_id", "index_version"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    job_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("indexing_jobs.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    repository_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    index_version: Mapped[str] = mapped_column(String(64), nullable=False)
    parser_engine: Mapped[str] = mapped_column(String(40), nullable=False, default="tree-sitter")
    files_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    files_parsed_ast: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    files_fallback_chunked: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    files_with_errors: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    files_skipped: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    symbols_extracted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    chunks_created: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    imports_extracted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    relationships_extracted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    parsing_errors: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONVariant, nullable=False, default=list
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class IndexBuildMetadata(Base):
    """Per-build version metadata for Stage 4 embeddings, pgvector, BM25S, and reranker config."""

    __tablename__ = "index_build_metadata"
    __table_args__ = (
        Index("ix_index_build_meta_repo_created", "repository_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    job_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("indexing_jobs.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    repository_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    commit_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    chunk_index_version: Mapped[str] = mapped_column(String(64), nullable=False)
    vector_index_version: Mapped[str] = mapped_column(String(64), nullable=False)
    bm25_index_version: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding_model: Mapped[str] = mapped_column(String(150), nullable=False)
    embedding_model_version: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding_dim: Mapped[int] = mapped_column(Integer, nullable=False)
    batch_size: Mapped[int] = mapped_column(Integer, nullable=False, default=32)
    chunks_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    chunks_embedded: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    chunks_reused: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    bm25_docs_indexed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    bm25_tokenizer_config: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict
    )
    reranker_config: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict
    )
    embedding_duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    bm25_duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )
