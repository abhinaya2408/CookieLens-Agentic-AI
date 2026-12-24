"""Automated tests for the vanilla HTML5/CSS3/JS dashboard served by FastAPI."""

from __future__ import annotations

import hashlib
from pathlib import Path

from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = PROJECT_ROOT / "frontend"
ORIGINAL_FRONTEND_DIR = PROJECT_ROOT.parent / "CookieLens" / "frontend"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_frontend_served_on_root_with_exact_original_assets() -> None:
    app = create_app(Settings(app_env="test", log_level="WARNING"))
    with TestClient(app) as client:
        index = client.get("/")
        assert index.status_code == 200
        assert "text/html" in index.headers["content-type"]
        assert " CookieLens" in index.text
        assert "AI-Powered Cookie Intelligence and Privacy Assistant" in index.text
        assert "Cookie Scanner" in index.text
        assert "Privacy Policy Analyzer" in index.text
        assert "Scan History" in index.text
        assert "CookieLens | AI-Assisted Privacy Intelligence" in index.text
        assert "<title>frontend</title>" in index.text

        css = client.get("/styles.css")
        assert css.status_code == 200
        assert "#0f172a" in css.text
        assert "#2dd4bf" in css.text

        favicon = client.get("/favicon.svg")
        assert favicon.status_code == 200
        original_favicon = ORIGINAL_FRONTEND_DIR / "public" / "favicon.svg"
        if original_favicon.is_file():
            assert hashlib.sha256(favicon.content).hexdigest() == _sha256(original_favicon)

        for script in ("charts.js", "policy.js", "history.js", "app.js"):
            resp = client.get(f"/js/{script}")
            assert resp.status_code == 200

        # API routes must remain unshadowed.
        assert client.get("/api/hello").text == "Welcome to CookieLens!"


def test_frontend_uses_zero_react_and_zero_inner_html() -> None:
    forbidden_tokens = (
        "innerHTML",
        "from 'react'",
        'from "react"',
        "require('react')",
        'require("react")',
        "React.createElement",
        "ReactDOM",
        "react-dom",
        "recharts",
    )
    for js_file in (FRONTEND_DIR / "js").glob("*.js"):
        source = js_file.read_text(encoding="utf-8")
        for token in forbidden_tokens:
            assert token not in source, f"{token!r} found in {js_file.name}"

    html = (FRONTEND_DIR / "index.html").read_text(encoding="utf-8")
    assert "react" not in html.lower()
    assert "vite" not in html.lower()
    assert "recharts" not in html.lower()
