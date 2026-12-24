"""Parity unit tests for keyword-based privacy policy RAG retrieval.

Directly verifies exact chunk size (1000), overlap (150), all 13 keywords,
scoring, stable sorting, top-6 limit, context formatting, and opt-in
additional retrieval against `PolicyRetrievalService.java` and `PolicyAnalysisService.java`.
"""

from __future__ import annotations

import pytest

from backend.services.policy_retrieval import (
    DEFAULT_CHUNK_OVERLAP,
    DEFAULT_CHUNK_SIZE,
    DEFAULT_MAX_CHUNKS,
    PRIVACY_KEYWORDS,
    PolicyRetrievalService,
    build_policy_context,
    calculate_relevance,
    create_chunks,
    retrieve_additional_chunks,
    retrieve_relevant_chunks,
)
from backend.tools.policy_tools import (
    build_policy_retrieval_tool,
    run_policy_retrieval_tool,
)


def _java_reference_chunks(text: str) -> list[str]:
    chunks: list[str] = []
    i = 0
    while i < len(text):
        end = min(i + 1000, len(text))
        chunks.append(text[i:end])
        if end == len(text):
            break
        i += 1000 - 150
    return chunks


def _java_reference_retrieve(text: str) -> list[str]:
    keywords = [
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
    ]
    chunks = _java_reference_chunks(text)

    def score(chunk: str) -> int:
        lower = chunk.lower()
        return sum(1 for kw in keywords if kw in lower)

    filtered = [c for c in chunks if score(c) > 0]
    filtered.sort(key=score, reverse=True)
    return filtered[:6]


def test_exact_baseline_constants() -> None:
    assert DEFAULT_CHUNK_SIZE == 1000
    assert DEFAULT_CHUNK_OVERLAP == 150
    assert DEFAULT_MAX_CHUNKS == 6
    assert PRIVACY_KEYWORDS == (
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


@pytest.mark.parametrize("length", [0, 1, 500, 1000, 1001, 1850, 2000, 3000])
def test_chunking_and_overlap_match_java_exactly(length: int) -> None:
    text = "".join(chr(65 + (i % 26)) for i in range(length))
    chunks = create_chunks(text)
    expected = _java_reference_chunks(text)
    assert chunks == expected

    if len(chunks) >= 2:
        assert chunks[0][-DEFAULT_CHUNK_OVERLAP:] == chunks[1][:DEFAULT_CHUNK_OVERLAP]


def test_chunking_rejects_invalid_parameters() -> None:
    with pytest.raises(ValueError, match="chunk_size"):
        create_chunks("abc", chunk_size=0)
    with pytest.raises(ValueError, match="overlap"):
        create_chunks("abc", chunk_size=100, overlap=-1)
    with pytest.raises(ValueError, match="overlap"):
        create_chunks("abc", chunk_size=100, overlap=100)


def test_keyword_scoring_distinct_and_case_insensitive() -> None:
    assert calculate_relevance("") == 0
    assert calculate_relevance(None) == 0
    assert calculate_relevance("No matching terms here at all.") == 0
    # Repeated keyword still scores only 1 point.
    assert calculate_relevance("cookie COOKIE Cookie cookies") == 1
    # All 13 distinct keywords score 13.
    all_kw_chunk = " ".join(kw.upper() for kw in PRIVACY_KEYWORDS)
    assert calculate_relevance(all_kw_chunk) == 13
    # third party vs third-party are counted separately in original Java.
    assert calculate_relevance("third party and third-party") == 2


def test_empty_and_non_matching_text_return_empty_results() -> None:
    service = PolicyRetrievalService()
    assert service.retrieve("").evidence == []
    assert service.retrieve("").total_chunks == 0
    assert service.retrieve("").context == ""
    assert service.retrieve(None).evidence == []
    assert retrieve_relevant_chunks("hello world " * 200) == []


def test_sorting_tie_breaking_limit_and_exact_java_parity() -> None:
    def pad(tag: str, body: str) -> str:
        # Place each section's keywords after the 150-char overlap boundary so each
        # chunk scores only its own keywords (clearly testing sorting & tie order).
        header = f"[{tag}] "
        lead = "o" * 160
        prefix = f"{header}{lead} {body} "
        return prefix + ("x" * (850 - len(prefix)))

    sections = [
        pad("C0", "unrelated filler"),
        pad("C1", "cookie privacy"),                                        # 2
        pad("C2", "cookie tracking advertising collect share consent"),     # 6
        pad("C3", "retention"),                                             # 1
        pad("C4", "cookie privacy"),                                        # 2 (tie after C1)
        pad("C5", "delete retention consent"),                              # 3
        pad("C6", "personal data personal information privacy"),            # 3 (tie after C5)
        pad("C7", "third party third-party share"),                         # 3 (tie after C6)
        pad("C8", "advertising tracking"),                                  # 2 (cut off beyond top 6)
        pad("C9", "consent"),                                               # 1 (cut off beyond top 6)
    ]
    policy_text = "".join(sections)

    expected = _java_reference_retrieve(policy_text)
    actual = retrieve_relevant_chunks(policy_text)
    assert actual == expected
    assert len(actual) == 6
    # Highest score first, preserving document order on ties.
    assert actual[0].startswith("[C2]")
    assert actual[1].startswith("[C5]")
    assert actual[2].startswith("[C6]")
    assert actual[3].startswith("[C7]")
    assert actual[4].startswith("[C1]")
    assert actual[5].startswith("[C4]")

    result = PolicyRetrievalService().retrieve(policy_text)
    assert result.retrieved_chunks == 6
    assert result.total_characters == len(policy_text)
    assert result.scores == [6, 3, 3, 3, 2, 2]
    assert result.context == build_policy_context(actual)


def test_context_format_exact_java_parity() -> None:
    context = build_policy_context(["First chunk", "Second chunk"])
    assert context == "Excerpt 1:\nFirst chunk\n\nExcerpt 2:\nSecond chunk\n\n"


def test_controlled_additional_retrieval_does_not_alter_baseline() -> None:
    def pad(tag: str, body: str) -> str:
        prefix = f"[{tag}] {body} "
        return prefix + ("z" * (850 - len(prefix)))

    policy_text = "".join(
        [
            pad("A1", "cookie tracking advertising collect share consent"),
            pad("A2", "personal data retention delete privacy"),
            pad("A3", "cookie privacy"),
            pad("A4", "tracking share"),
            pad("A5", "advertising consent"),
            pad("A6", "collect delete"),
            pad("A7", "gdpr ccpa opt-out rights"),
            pad("A8", "unrelated filler"),
        ]
    )

    baseline = retrieve_relevant_chunks(policy_text)
    assert len(baseline) == 6

    # Unseen chunk A7 matches opt-in extra keyword without changing baseline.
    extra = retrieve_additional_chunks(
        policy_text,
        already_retrieved=baseline,
        extra_keywords=["gdpr", "opt-out"],
        max_additional=2,
    )
    assert len(extra) >= 1
    assert any("[A7]" in chunk for chunk in extra)
    assert all(chunk not in baseline for chunk in extra)
    # Baseline output remains identical.
    assert retrieve_relevant_chunks(policy_text) == baseline


def test_reusable_langgraph_policy_retrieval_tool() -> None:
    sample = "We collect cookies and share personal data with third-party advertising partners."
    output = run_policy_retrieval_tool(sample)
    assert output.retrieved_chunks == 1
    assert output.evidence == [sample]
    assert output.context == f"Excerpt 1:\n{sample}\n\n"

    tool = build_policy_retrieval_tool()
    assert tool.name == "retrieve_policy_excerpts"
    payload = tool.invoke({"text": sample})
    assert payload["retrievedChunks"] == 1
    # Distinct keywords: collect, cookie, share, personal data, third-party, advertising (6)
    assert payload["scores"][0] == 6
    assert payload["context"] == f"Excerpt 1:\n{sample}\n\n"
