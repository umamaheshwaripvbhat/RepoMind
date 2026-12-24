"""Pydantic v2 response schemas for Stage 3 Tree-sitter parsing, symbols, chunks, and imports."""

from typing import Any
from uuid import UUID

from pydantic import BaseModel

from app.models.parsing import SymbolType
from app.models.repository import ParserType, ParseStatus, RepositoryStatus
from app.schemas.common import UTCDatetime
from app.schemas.repository import IndexingJobResponse


class ParsingErrorItem(BaseModel):
    file_path: str
    language: str
    line_number: int
    column: int | None = None
    message: str


class ParsingJobMetadataResponse(BaseModel):
    id: UUID
    job_id: UUID
    repository_id: UUID
    index_version: str
    parser_engine: str
    files_total: int
    files_parsed_ast: int
    files_fallback_chunked: int
    files_with_errors: int
    files_skipped: int
    symbols_extracted: int
    chunks_created: int
    imports_extracted: int
    relationships_extracted: int
    parsing_errors: list[ParsingErrorItem]
    created_at: UTCDatetime
    updated_at: UTCDatetime


class ParsingStatusResponse(BaseModel):
    repository_id: UUID
    repository_status: RepositoryStatus
    current_index_version: str | None
    symbol_count: int
    chunk_count: int
    parsing_error_count: int
    last_parsed_at: UTCDatetime | None
    latest_parsing_job: IndexingJobResponse | None
    metadata: ParsingJobMetadataResponse | None


class FileContentResponse(BaseModel):
    file_id: UUID
    repository_id: UUID
    file_path: str
    branch: str
    language: str
    parser_type: ParserType
    parse_status: ParseStatus
    parse_error: str | None
    line_count: int
    byte_size: int
    content_hash: str
    secrets_redacted_count: int
    content: str


class CodeSymbolItem(BaseModel):
    """Extracted AST symbol using 1-based inclusive line and Unicode character column ranges."""

    id: UUID
    repository_id: UUID
    file_id: UUID
    name: str
    qualified_name: str
    symbol_type: SymbolType
    language: str
    parent_symbol_id: UUID | None
    start_line: int
    end_line: int
    start_column: int
    end_column: int
    signature: str | None
    content_hash: str
    index_version: str
    file_path: str
    parameters: list[str]
    docstring: str | None
    is_exported: bool
    citation_location: str
    created_at: UTCDatetime


class SymbolRelationshipItem(BaseModel):
    id: UUID
    source_symbol_id: UUID
    target_symbol_id: UUID | None
    target_name: str
    relationship_type: str
    resolution_status: str
    line_number: int


class CodeChunkItem(BaseModel):
    """AST-aware or fallback code chunk with 1-based inclusive line ranges and linked symbol IDs."""

    id: UUID
    repository_id: UUID
    file_id: UUID
    symbol_ids: list[UUID]
    chunk_type: str
    start_line: int
    end_line: int
    content: str
    content_hash: str
    token_count: int
    index_version: str
    file_path: str
    branch: str
    language: str
    chunk_index: int
    symbol_name: str | None
    parent_symbol: str | None
    embedding_text: str
    contains_redacted_secrets: bool
    citation_location: str
    metadata: dict[str, Any]
    created_at: UTCDatetime


class FileImportItem(BaseModel):
    id: UUID
    file_id: UUID
    source_module: str
    imported_names: list[str]
    alias: str | None
    import_kind: str
    is_relative: bool
    line_number: int
    raw_statement: str


class CodeSymbolDetailResponse(CodeSymbolItem):
    parent_symbol: CodeSymbolItem | None
    children: list[CodeSymbolItem]
    relationships: list[SymbolRelationshipItem]
    chunks: list[CodeChunkItem]
