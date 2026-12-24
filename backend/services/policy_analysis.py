"""Complete privacy policy analysis orchestrator matching `PolicyAnalysisService.java`.

Pipeline:
1. Extract visible policy text via `PolicyExtractionService` (hardened Chromium).
2. Retrieve relevant overlapping excerpts via `PolicyRetrievalService` (exact 1000/150/6).
3. Reject policies with zero relevant excerpts (`No relevant privacy policy information found`).
4. Build numbered `"Excerpt N:\\n<chunk>\\n\\n"` context.
5. Analyze excerpts via `GroqService.aanalyze_policy` (untrusted-data boundaries & fallbacks).
6. Return exact 5-key response: `policyUrl`, `totalCharacters`, `retrievedChunks`, `analysis`, `evidence`.
"""

from __future__ import annotations

import logging
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from backend.services.groq_client import GroqService
from backend.services.policy_extraction import PolicyExtractionService
from backend.services.policy_retrieval import ERR_NO_RELEVANT_INFO, PolicyRetrievalService

logger = logging.getLogger("cookielens.policy_analysis")


class PolicyAnalysisError(ValueError):
    """Raised when retrieved policy evidence is insufficient for analysis.

    Subclasses `ValueError` (analogous to Java `IllegalArgumentException`) so
    API routes return HTTP 400 with safe, original-parity error messages.
    """


class PolicyAnalysisResult(BaseModel):
    """Exact API contract matching `PolicyAnalysisService.analyzePolicy` return map."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    policy_url: str = Field(..., alias="policyUrl")
    total_characters: int = Field(..., ge=0, alias="totalCharacters")
    retrieved_chunks: int = Field(..., ge=0, alias="retrievedChunks")
    analysis: str
    evidence: list[str] = Field(default_factory=list)

    def to_api_dict(self) -> dict[str, Any]:
        """Return exact Spring Boot JSON response keys."""
        return {
            "policyUrl": self.policy_url,
            "totalCharacters": self.total_characters,
            "retrievedChunks": self.retrieved_chunks,
            "analysis": self.analysis,
            "evidence": self.evidence,
        }


class PolicyAnalysisService:
    """Integrates extraction, keyword RAG retrieval, and Groq summarization."""

    def __init__(
        self,
        *,
        extraction_service: PolicyExtractionService | None = None,
        retrieval_service: PolicyRetrievalService | None = None,
        groq_service: GroqService | None = None,
    ) -> None:
        self._extraction_service = extraction_service or PolicyExtractionService()
        self._retrieval_service = retrieval_service or PolicyRetrievalService()
        self._groq_service = groq_service or GroqService()

    async def analyze_policy(self, url: str) -> PolicyAnalysisResult:
        """Execute end-to-end RAG privacy policy analysis matching original Java behavior."""
        # Step 1: Extract visible privacy policy text safely (validates URL & final URL).
        extraction = await self._extraction_service.extract_policy_details(url)

        # Step 2: Retrieve relevant overlapping policy chunks.
        retrieval = self._retrieval_service.retrieve(extraction.text)
        if not retrieval.evidence:
            raise PolicyAnalysisError(ERR_NO_RELEVANT_INFO)

        # Step 3 & 4: Generate grounded plain-English summary from numbered excerpts.
        analysis = await self._groq_service.aanalyze_policy(retrieval.context)

        logger.info(
            "Policy analysis completed: total_characters=%d retrieved_chunks=%d",
            extraction.total_characters,
            retrieval.retrieved_chunks,
        )

        # Preserve original Java `Map.of("policyUrl", url, ...)` contract.
        return PolicyAnalysisResult(
            policyUrl=url,
            totalCharacters=extraction.total_characters,
            retrievedChunks=retrieval.retrieved_chunks,
            analysis=analysis,
            evidence=retrieval.evidence,
        )
