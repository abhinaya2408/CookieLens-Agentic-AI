"""LangGraph workflow orchestrator with isolated operation paths and bounded recursion."""

from __future__ import annotations

from typing import Any

from langgraph.graph import END, START, StateGraph

from backend.agents.nodes import (
    build_nodes,
    route_after_policy_verification,
    route_after_validation,
    route_if_no_errors,
)
from backend.agents.registry import CookieLensToolRegistry, build_default_tool_registry
from backend.agents.state import CookieLensState, create_initial_state
from backend.utils.url_validation import UrlValidator

DEFAULT_RECURSION_LIMIT = 20


def build_cookielens_graph(
    registry: CookieLensToolRegistry | None = None,
    *,
    validator: UrlValidator | None = None,
) -> Any:
    """Compile the CookieLens `StateGraph` with explicit START/END and separate paths."""
    active_registry = registry or build_default_tool_registry()
    nodes = build_nodes(active_registry, validator=validator)

    graph = StateGraph(CookieLensState)
    for name, node_fn in nodes.items():
        graph.add_node(name, node_fn)

    # Explicit start -> validation -> separate paths per operation
    graph.add_edge(START, "validate_request")
    graph.add_conditional_edges(
        "validate_request",
        route_after_validation,
        {
            "detect_cookies": "detect_cookies",
            "discover_policy": "discover_policy",
            "extract_policy": "extract_policy",
            "finalize_error": "finalize_error",
        },
    )

    # Path 1: Cookie analysis workflow
    graph.add_conditional_edges(
        "detect_cookies",
        route_if_no_errors("analyze_cookies_deterministic"),
        {
            "analyze_cookies_deterministic": "analyze_cookies_deterministic",
            "finalize_error": "finalize_error",
        },
    )
    graph.add_conditional_edges(
        "analyze_cookies_deterministic",
        route_if_no_errors("explain_cookies"),
        {
            "explain_cookies": "explain_cookies",
            "finalize_error": "finalize_error",
        },
    )
    graph.add_conditional_edges(
        "explain_cookies",
        route_if_no_errors("verify_cookie_scan"),
        {
            "verify_cookie_scan": "verify_cookie_scan",
            "finalize_error": "finalize_error",
        },
    )
    graph.add_conditional_edges(
        "verify_cookie_scan",
        route_if_no_errors("build_cookie_response"),
        {
            "build_cookie_response": "build_cookie_response",
            "finalize_error": "finalize_error",
        },
    )
    graph.add_edge("build_cookie_response", END)

    # Path 2: Privacy policy discovery workflow
    graph.add_conditional_edges(
        "discover_policy",
        route_if_no_errors("verify_policy_discovery"),
        {
            "verify_policy_discovery": "verify_policy_discovery",
            "finalize_error": "finalize_error",
        },
    )
    graph.add_conditional_edges(
        "verify_policy_discovery",
        route_if_no_errors("build_policy_discovery_response"),
        {
            "build_policy_discovery_response": "build_policy_discovery_response",
            "finalize_error": "finalize_error",
        },
    )
    graph.add_edge("build_policy_discovery_response", END)

    # Path 3: Privacy policy analysis (RAG) workflow with bounded retry
    graph.add_conditional_edges(
        "extract_policy",
        route_if_no_errors("retrieve_policy"),
        {
            "retrieve_policy": "retrieve_policy",
            "finalize_error": "finalize_error",
        },
    )
    graph.add_conditional_edges(
        "retrieve_policy",
        route_if_no_errors("analyze_policy"),
        {
            "analyze_policy": "analyze_policy",
            "finalize_error": "finalize_error",
        },
    )
    graph.add_conditional_edges(
        "analyze_policy",
        route_if_no_errors("verify_policy_analysis"),
        {
            "verify_policy_analysis": "verify_policy_analysis",
            "finalize_error": "finalize_error",
        },
    )
    graph.add_conditional_edges(
        "verify_policy_analysis",
        route_after_policy_verification,
        {
            "analyze_policy": "analyze_policy",
            "build_policy_analysis_response": "build_policy_analysis_response",
            "finalize_error": "finalize_error",
        },
    )
    graph.add_edge("build_policy_analysis_response", END)

    # Explicit error termination
    graph.add_edge("finalize_error", END)

    return graph.compile()


async def run_cookielens_workflow(
    operation: str,
    *,
    website_url: str = "",
    policy_url: str = "",
    registry: CookieLensToolRegistry | None = None,
    validator: UrlValidator | None = None,
    max_retries: int = 1,
    recursion_limit: int = DEFAULT_RECURSION_LIMIT,
) -> CookieLensState:
    """Execute the compiled LangGraph workflow with bounded recursion."""
    compiled = build_cookielens_graph(registry=registry, validator=validator)
    initial_state = create_initial_state(
        operation,
        website_url=website_url,
        policy_url=policy_url,
        max_retries=max_retries,
    )
    return await compiled.ainvoke(
        initial_state,
        config={"recursion_limit": recursion_limit},
    )


def get_graph_mermaid(
    registry: CookieLensToolRegistry | None = None,
    *,
    validator: UrlValidator | None = None,
) -> str:
    """Return Mermaid diagram text for the compiled CookieLens workflow graph."""
    compiled = build_cookielens_graph(registry=registry, validator=validator)
    return compiled.get_graph().draw_mermaid()
