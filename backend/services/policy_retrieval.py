"""Keyword-based privacy policy RAG retrieval matching `PolicyRetrievalService.java`.

Exact baseline parameters (authority: `com.cookielens.service.PolicyRetrievalService`):
- Chunk size: `1000` characters
- Chunk overlap: `150` characters (step size = `850`)
- Keywords: exact 13 lowercase phrases (+1 per distinct keyword present per chunk)
- Filter: `score > 0`
- Sort: descending by score (stable document order on ties)
- Limit: top `6` chunks
- Context format (`PolicyAnalysisService.java`): `"Excerpt {i}:\\n{chunk}\\n\\n"`

No paid embedding APIs or vector databases are used. Controlled additional
retrieval (`retrieve_additional_chunks`) is strictly opt-in for future LangGraph
agent nodes when baseline evidence is insufficient and never alters baseline output.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

DEFAULT_CHUNK_SIZE = 1000
DEFAULT_CHUNK_OVERLAP = 150
DEFAULT_MAX_CHUNKS = 6
ERR_NO_RELEVANT_INFO = "No relevant privacy policy information found"

PRIVACY_KEYWORDS: tuple[str, ...] = (
    "cookie",
    "tracking",
    "advertising",
    "personal data",
    "personal information",
    "third party",
    "third-party",
    "collect",
    "share",
    "consent",
    "retention",
    "delete",
    "privacy",
)


class PolicyRetrievalResult(BaseModel):
    """Structured output of keyword-based privacy policy retrieval."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    total_characters: int = Field(..., ge=0, alias="totalCharacters")
    total_chunks: int = Field(..., ge=0, alias="totalChunks")
    retrieved_chunks: int = Field(..., ge=0, alias="retrievedChunks")
    evidence: list[str] = Field(default_factory=list)
    scores: list[int] = Field(default_factory=list)
    context: str = ""

    def to_payload(self) -> dict[str, Any]:
        return {
            "totalCharacters": self.total_characters,
            "totalChunks": self.total_chunks,
            "retrievedChunks": self.retrieved_chunks,
            "evidence": self.evidence,
            "scores": self.scores,
            "context": self.context,
        }


def create_chunks(
    text: str | None,
    *,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_CHUNK_OVERLAP,
) -> list[str]:
    """Split text into overlapping chunks matching `PolicyRetrievalService.createChunks`."""
    if chunk_size <= 0:
        raise ValueError("chunk_size must be greater than 0")
    if overlap < 0 or overlap >= chunk_size:
        raise ValueError("overlap must be >= 0 and less than chunk_size")
    if not text:
        return []

    chunks: list[str] = []
    step = chunk_size - overlap
    length = len(text)
    index = 0

    while index < length:
        end = min(index + chunk_size, length)
        chunks.append(text[index:end])
        if end == length:
            break
        index += step

    return chunks


def calculate_relevance(
    chunk: str | None,
    *,
    keywords: Sequence[str] = PRIVACY_KEYWORDS,
) -> int:
    """Count distinct matching keywords in `chunk` (case-insensitive substring match)."""
    if not chunk:
        return 0

    lower = chunk.lower()
    score = 0
    for keyword in keywords:
        if keyword.lower() in lower:
            score += 1
    return score


def retrieve_relevant_chunks(
    text: str | None,
    *,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_CHUNK_OVERLAP,
    max_chunks: int = DEFAULT_MAX_CHUNKS,
    keywords: Sequence[str] = PRIVACY_KEYWORDS,
) -> list[str]:
    """Return top `max_chunks` chunks with `score > 0`, sorted descending (stable)."""
    if max_chunks <= 0 or not text:
        return []

    chunks = create_chunks(text, chunk_size=chunk_size, overlap=overlap)
    scored = [
        (chunk, calculate_relevance(chunk, keywords=keywords))
        for chunk in chunks
    ]
    matching = [item for item in scored if item[1] > 0]
    # Python's Timsort is stable, preserving original document order on equal scores.
    matching.sort(key=lambda item: item[1], reverse=True)
    return [chunk for chunk, _score in matching[:max_chunks]]


def build_policy_context(chunks: Sequence[str]) -> str:
    """Format retrieved chunks verbatim as `PolicyAnalysisService.java` does."""
    parts: list[str] = []
    for index, chunk in enumerate(chunks, start=1):
        parts.append(f"Excerpt {index}:\n{chunk}\n\n")
    return "".join(parts)


def retrieve_additional_chunks(
    text: str | None,
    *,
    already_retrieved: Sequence[str],
    extra_keywords: Sequence[str] | None = None,
    max_additional: int = 4,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_CHUNK_OVERLAP,
) -> list[str]:
    """Opt-in helper for agent-controlled secondary retrieval when evidence is sparse.

    Does NOT modify baseline retrieval results; returns only unseen chunks matching
    `PRIVACY_KEYWORDS` plus any caller-supplied `extra_keywords`.
    """
    if max_additional <= 0 or not text:
        return []

    combined_keywords = list(PRIVACY_KEYWORDS)
    if extra_keywords:
        for kw in extra_keywords:
            normalized = kw.strip().lower()
            if normalized and normalized not in combined_keywords:
                combined_keywords.append(normalized)

    seen = set(already_retrieved)
    chunks = create_chunks(text, chunk_size=chunk_size, overlap=overlap)
    scored = [
        (chunk, calculate_relevance(chunk, keywords=combined_keywords))
        for chunk in chunks
        if chunk not in seen
    ]
    matching = [item for item in scored if item[1] > 0]
    matching.sort(key=lambda item: item[1], reverse=True)
    return [chunk for chunk, _score in matching[:max_additional]]


class PolicyRetrievalService:
    """Service wrapper preserving `PolicyRetrievalService.java` and context formatting."""

    def __init__(
        self,
        *,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
        overlap: int = DEFAULT_CHUNK_OVERLAP,
        max_chunks: int = DEFAULT_MAX_CHUNKS,
        keywords: Sequence[str] = PRIVACY_KEYWORDS,
    ) -> None:
        if chunk_size <= 0:
            raise ValueError("chunk_size must be greater than 0")
        if overlap < 0 or overlap >= chunk_size:
            raise ValueError("overlap must be >= 0 and less than chunk_size")
        self._chunk_size = chunk_size
        self._overlap = overlap
        self._max_chunks = max_chunks
        self._keywords = tuple(keywords)

    def create_chunks(self, text: str | None) -> list[str]:
        return create_chunks(text, chunk_size=self._chunk_size, overlap=self._overlap)

    def calculate_relevance(self, chunk: str | None) -> int:
        return calculate_relevance(chunk, keywords=self._keywords)

    def retrieve_relevant_chunks(self, text: str | None) -> list[str]:
        return retrieve_relevant_chunks(
            text,
            chunk_size=self._chunk_size,
            overlap=self._overlap,
            max_chunks=self._max_chunks,
            keywords=self._keywords,
        )

    def retrieve(self, text: str | None) -> PolicyRetrievalResult:
        """Run baseline retrieval and return excerpts, scores, counts, and formatted context."""
        safe_text = text or ""
        all_chunks = self.create_chunks(safe_text)
        evidence = self.retrieve_relevant_chunks(safe_text)
        scores = [self.calculate_relevance(chunk) for chunk in evidence]
        context = build_policy_context(evidence)
        return PolicyRetrievalResult(
            totalCharacters=len(safe_text),
            totalChunks=len(all_chunks),
            retrievedChunks=len(evidence),
            evidence=evidence,
            scores=scores,
            context=context,
        )
