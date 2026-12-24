"""Automated calculation & parity tests for vanilla charts/analytics (`frontend/js/charts.js`)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CHARTS_JS = PROJECT_ROOT / "frontend" / "js" / "charts.js"


def _run_node(script: str) -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js not available")
    proc = subprocess.run(
        [node, "-e", script],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout)


def test_chart_calculations_mixed_fixture_match_original() -> None:
    fixtures = [
        {"name": "AEC", "category": "Essential", "riskLevel": "Low", "recommendation": "Accept"},
        {"name": "theme", "category": "Functional", "riskLevel": "Low", "recommendation": "Customize"},
        {"name": "_ga", "category": "Analytics", "riskLevel": "Medium", "recommendation": "Reject"},
        {"name": "NID", "category": "Advertising", "riskLevel": "Medium", "recommendation": "Reject"},
        {"name": "IDE", "category": "Advertising", "riskLevel": "High", "recommendation": "Reject"},
        {"name": "mystery", "category": "Unknown", "riskLevel": "Low", "recommendation": "Customize"},
    ]
    script = f"""
const charts = require({json.dumps(str(CHARTS_JS))});
const cookies = {json.dumps(fixtures)};
const summary = charts.computeRiskSummary(cookies);
const recs = charts.computeRecommendationCounts(cookies);
const cats = charts.computeCategoryDistribution(cookies);
const grad = charts.buildDonutGradient(summary);
console.log(JSON.stringify({{ summary, recs, cats, grad, colors: charts.RISK_COLORS }}));
"""
    data = _run_node(script)

    assert data["summary"]["total"] == 6
    assert data["summary"]["low"] == 3
    assert data["summary"]["medium"] == 2
    assert data["summary"]["high"] == 1
    assert data["summary"]["lowPercent"] == 50
    assert data["recs"] == {"accept": 1, "reject": 3, "customize": 2}
    assert [(c["category"], c["count"], c["color"]) for c in data["cats"]] == [
        ("Essential", 1, "#4ade80"),
        ("Functional", 1, "#60a5fa"),
        ("Analytics", 1, "#a78bfa"),
        ("Advertising", 2, "#f87171"),
        ("Unknown", 1, "#94a3b8"),
    ]
    assert "conic-gradient(#4ade80 0% 50%, #facc15 50% " in data["grad"]
    assert data["colors"] == {"Low": "#4ade80", "Medium": "#facc15", "High": "#f87171"}


def test_zero_cookies_produce_no_nan_or_invalid_gradient() -> None:
    script = f"""
const charts = require({json.dumps(str(CHARTS_JS))});
const summary = charts.computeRiskSummary([]);
const recs = charts.computeRecommendationCounts([]);
const cats = charts.computeCategoryDistribution([]);
const grad = charts.buildDonutGradient(summary);
const fullArc = charts.donutArcPath(180, 115, 55, 90, -Math.PI / 2, -Math.PI / 2 + Math.PI * 2);
console.log(JSON.stringify({{ summary, recs, cats, grad, fullArc }}));
"""
    data = _run_node(script)

    assert data["summary"] == {
        "total": 0,
        "low": 0,
        "medium": 0,
        "high": 0,
        "lowPercent": 0,
        "mediumStopPercent": 0,
        "mediumPercent": 0,
        "highPercent": 0,
    }
    assert data["recs"] == {"accept": 0, "reject": 0, "customize": 0}
    assert all(c["count"] == 0 and c["percentage"] == 0 for c in data["cats"])
    assert data["grad"] == "#334155"
    assert "NaN" not in data["fullArc"]
    assert data["fullArc"].count("Z") == 2


def test_unlisted_category_maps_safely_to_unknown() -> None:
    script = f"""
const charts = require({json.dumps(str(CHARTS_JS))});
const cats = charts.computeCategoryDistribution([{{ category: "VendorCustom" }}, null]);
console.log(JSON.stringify({{ cats }}));
"""
    data = _run_node(script)
    unknown = next(c for c in data["cats"] if c["category"] == "Unknown")
    assert unknown["count"] == 1
    assert unknown["percentage"] == 50
