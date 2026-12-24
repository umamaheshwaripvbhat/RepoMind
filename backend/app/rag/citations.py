"""Strict citation extraction and validation against retrieved repository evidence.

Why validate citations on the backend?
Even well-prompted LLMs occasionally hallucinate `[E9]` when only `[E1]`..`[E4]`
were supplied. This validator:
1. Parses every `[E<n>]` citation marker from the generated answer.
2. Keeps ONLY citation IDs present in the actual assembled evidence map.
3. Strips invented or out-of-range markers from the persisted/rendered answer so
   users never click broken or fabricated citations.
4. Builds ground-truth citation records directly from our indexed repository chunks
   (never from paths or line numbers typed by the LLM).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.rag.context_builder import EvidenceItem

_CITATION_TOKEN_RE = re.compile(r"\[(E\d+)\]")


@dataclass(frozen=True, slots=True)
class ValidatedCitation:
    citation_id: str
    chunk_id: str
    repository_id: str
    file_id: str
    file_path: str
    symbol_name: str | None
    language: str
    start_line: int
    end_line: int
    snippet: str
    commit_sha: str | None
    chunk_index_version: str | None
    rank: int
    is_referenced_in_answer: bool


@dataclass(frozen=True, slots=True)
class CitationValidationResult:
    sanitized_answer: str
    referenced_ids: list[str]
    invalid_ids: list[str]
    citations: list[ValidatedCitation]


def validate_and_sanitize_citations(
    *,
    answer_text: str,
    evidence_by_id: dict[str, EvidenceItem],
    include_unreferenced_evidence: bool = False,
) -> CitationValidationResult:
    """Validate every `[E<n>]` marker in `answer_text` against `evidence_by_id`."""
    referenced_ids: list[str] = []
    invalid_ids: list[str] = []

    def _replace(match: re.Match[str]) -> str:
        cid = match.group(1)
        if cid in evidence_by_id:
            if cid not in referenced_ids:
                referenced_ids.append(cid)
            return f"[{cid}]"
        if cid not in invalid_ids:
            invalid_ids.append(cid)
        # Strip hallucinated citation ID cleanly
        return ""

    sanitized = _CITATION_TOKEN_RE.sub(_replace, answer_text)
    # Clean up any double spaces left behind by stripping invalid markers
    sanitized = re.sub(r"[ \t]{2,}", " ", sanitized)
    sanitized = re.sub(r" +([.,;:!?])", r"\1", sanitized).strip()

    citations: list[ValidatedCitation] = []
    seen: set[str] = set()

    # Order cited evidence first in order of appearance
    for cid in referenced_ids:
        ev = evidence_by_id[cid]
        seen.add(cid)
        citations.append(
            ValidatedCitation(
                citation_id=ev.evidence_id,
                chunk_id=ev.chunk_id,
                repository_id=ev.repository_id,
                file_id=ev.file_id,
                file_path=ev.file_path,
                symbol_name=ev.symbol_name,
                language=ev.language,
                start_line=ev.start_line,
                end_line=ev.end_line,
                snippet=ev.content,
                commit_sha=ev.commit_sha,
                chunk_index_version=ev.chunk_index_version,
                rank=ev.rank,
                is_referenced_in_answer=True,
            )
        )

    if include_unreferenced_evidence:
        for cid, ev in evidence_by_id.items():
            if cid in seen:
                continue
            citations.append(
                ValidatedCitation(
                    citation_id=ev.evidence_id,
                    chunk_id=ev.chunk_id,
                    repository_id=ev.repository_id,
                    file_id=ev.file_id,
                    file_path=ev.file_path,
                    symbol_name=ev.symbol_name,
                    language=ev.language,
                    start_line=ev.start_line,
                    end_line=ev.end_line,
                    snippet=ev.content,
                    commit_sha=ev.commit_sha,
                    chunk_index_version=ev.chunk_index_version,
                    rank=ev.rank,
                    is_referenced_in_answer=False,
                )
            )

    return CitationValidationResult(
        sanitized_answer=sanitized,
        referenced_ids=referenced_ids,
        invalid_ids=invalid_ids,
        citations=citations,
    )
