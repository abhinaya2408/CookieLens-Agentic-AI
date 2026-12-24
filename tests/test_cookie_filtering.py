"""Automated tests verifying cookie details parity and local interactive filtering.

Verifies:
- Original Chrome extension (`extension/popup.js`) preserves all exact table columns,
  filter IDs, badges, expandable detail rows, and pure client-side filtering (no fetch).
- Original web dashboard (`frontend/js/app.js`) preserves exact cookie card fields and
  does NOT add unrequested filter controls that were absent in original `App.jsx`.
- Actual filtering logic executes cleanly in Node across every filter individually,
  in combination, empty matches, and reset.
- No cookie `value` is ever rendered in either UI.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
POPUP_JS = PROJECT_ROOT / "extension" / "popup.js"
APP_JS = PROJECT_ROOT / "frontend" / "js" / "app.js"


def _extract_filter_fn_js() -> str:
    """Extract the exact filter predicate from `extension/popup.js` for Node execution."""
    source = POPUP_JS.read_text(encoding="utf-8")
    match = re.search(
        r"const filtered = cookies\.filter\(cookie => \{(.*?)\n\s*\}\)",
        source,
        re.DOTALL,
    )
    assert match is not None, "Could not locate cookie filter predicate in extension/popup.js"
    body = match.group(1)
    return f"""
function runFilter(cookies, keywordRaw, riskVal, categoryVal, recommendationVal) {{
  const keyword = (keywordRaw || '').trim().toLowerCase();
  const risk = {{ value: riskVal || '' }};
  const category = {{ value: categoryVal || '' }};
  const recommendation = {{ value: recommendationVal || '' }};
  const filtered = cookies.filter(cookie => {{{body}
  }});
  return {{
    count: filtered.length,
    label: `Showing ${{filtered.length}} of ${{cookies.length}} cookies`,
    names: filtered.map(c => c.name),
  }};
}}
"""


def _run_node(script: str) -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js not available")
    proc = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True)
    return json.loads(proc.stdout)


FIXTURE_COOKIES = [
    {
        "name": "AEC", "domain": ".google.com", "path": "/", "expires": -1.0,
        "secure": True, "httpOnly": True, "sameSite": "LAX",
        "category": "Essential", "party": "First-party",
        "riskScore": 0, "riskLevel": "Low",
        "recommendation": "Accept", "recommendationReason": "Likely required for basic website functionality.",
        "aiExplanation": "Essential cookie.",
    },
    {
        "name": "theme", "domain": ".example.com", "path": "/", "expires": -1.0,
        "secure": True, "httpOnly": False, "sameSite": "LAX",
        "category": "Functional", "party": "First-party",
        "riskScore": 20, "riskLevel": "Low",
        "recommendation": "Customize", "recommendationReason": "Accept only if you need personalization.",
        "aiExplanation": "Theme preference.",
    },
    {
        "name": "_ga", "domain": ".example.com", "path": "/", "expires": 1893456000.0,
        "secure": False, "httpOnly": False, "sameSite": "LAX",
        "category": "Analytics", "party": "First-party",
        "riskScore": 50, "riskLevel": "Medium",
        "recommendation": "Reject", "recommendationReason": "May collect browsing and usage information.",
        "aiExplanation": "Google Analytics cookie.",
    },
    {
        "name": "IDE", "domain": ".doubleclick.net", "path": "/", "expires": 1893456000.0,
        "secure": True, "httpOnly": True, "sameSite": "NONE",
        "category": "Advertising", "party": "Third-party",
        "riskScore": 75, "riskLevel": "High",
        "recommendation": "Reject", "recommendationReason": "This cookie has a high potential privacy risk.",
        "aiExplanation": "DoubleClick advertising cookie.",
    },
    {
        "name": "mystery", "domain": ".cdn-widget.net", "path": "/", "expires": -1.0,
        "secure": True, "httpOnly": False, "sameSite": "LAX",
        "category": "Unknown", "party": "Third-party",
        "riskScore": 55, "riskLevel": "Medium",
        "recommendation": "Customize", "recommendationReason": "Cookie purpose is uncertain. Review before accepting.",
        "aiExplanation": "Purpose uncertain.",
    },
]


def test_extension_filters_individually_combined_empty_and_reset() -> None:
    fn_js = _extract_filter_fn_js()
    script = f"""
{fn_js}
const cookies = {json.dumps(FIXTURE_COOKIES)};
console.log(JSON.stringify({{
  all: runFilter(cookies, '', '', '', ''),
  byName: runFilter(cookies, '  aec ', '', '', ''),
  byDomain: runFilter(cookies, 'doubleclick', '', '', ''),
  byRiskLow: runFilter(cookies, '', 'Low', '', ''),
  byRiskMed: runFilter(cookies, '', 'Medium', '', ''),
  byRiskHigh: runFilter(cookies, '', 'High', '', ''),
  byCategory: runFilter(cookies, '', '', 'Advertising', ''),
  byRec: runFilter(cookies, '', '', '', 'Customize'),
  combined: runFilter(cookies, 'example', 'Medium', 'Analytics', 'Reject'),
  noMatch: runFilter(cookies, 'nonexistent', 'High', 'Essential', 'Accept'),
}}));
"""
    res = _run_node(script)

    assert res["all"]["names"] == ["AEC", "theme", "_ga", "IDE", "mystery"]
    assert res["all"]["label"] == "Showing 5 of 5 cookies"
    assert res["byName"]["names"] == ["AEC"]
    assert res["byDomain"]["names"] == ["IDE"]
    assert res["byRiskLow"]["names"] == ["AEC", "theme"]
    assert res["byRiskMed"]["names"] == ["_ga", "mystery"]
    assert res["byRiskHigh"]["names"] == ["IDE"]
    assert res["byCategory"]["names"] == ["IDE"]
    assert res["byRec"]["names"] == ["theme", "mystery"]
    assert res["combined"]["names"] == ["_ga"]
    assert res["combined"]["label"] == "Showing 1 of 5 cookies"
    assert res["noMatch"]["names"] == []
    assert res["noMatch"]["label"] == "Showing 0 of 5 cookies"


def test_extension_table_headers_controls_and_local_only_filtering() -> None:
    source = POPUP_JS.read_text(encoding="utf-8")
    for header in (
        "<th>Cookie Name</th>",
        "<th>Category</th>",
        "<th>Party</th>",
        "<th>Risk Level</th>",
        "<th>Risk Score</th>",
        "<th>Recommendation</th>",
        "<th>AI Analysis</th>",
    ):
        assert header in source

    for control_id in (
        "cookieSearch",
        "riskFilter",
        "categoryFilter",
        "recommendationFilter",
        "resetFilters",
        "matchingCount",
    ):
        assert control_id in source

    # Filter block must NOT invoke fetch (strictly local client-side filtering).
    filter_block = source[source.index("function displayCookieTable"):source.index("function renderCookieRows")]
    assert "fetch(" not in filter_block
    assert "cookie.value" not in source


def test_web_dashboard_preserves_original_cards_without_unrequested_filters() -> None:
    source = APP_JS.read_text(encoding="utf-8")
    for label in ("Domain:", "Category:", "Party:", "Secure:", "HttpOnly:", "SameSite:", "Risk:"):
        assert label in source
    assert "AI Explanation" in source
    assert "Privacy Recommendation" in source
    assert "cookie.value" not in source

    # Original React App.jsx did NOT have search/filter controls on the web dashboard.
    for absent_id in ("cookieSearch", "riskFilter", "categoryFilter", "recommendationFilter", "resetFilters"):
        assert absent_id not in source
