"""Compatibility checks for the migrated Chrome Extension Manifest V3."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app

PROJECT_ROOT = Path(__file__).resolve().parent.parent
EXT_DIR = PROJECT_ROOT / "extension"
ORIGINAL_EXT_DIR = PROJECT_ROOT.parent / "CookieLens" / "extension"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_manifest_and_assets_valid_and_icons_match_original_byte_for_byte() -> None:
    manifest = json.loads((EXT_DIR / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["manifest_version"] == 3
    assert manifest["name"] == "CookieLens"
    assert manifest["permissions"] == ["activeTab", "storage"]
    assert manifest["host_permissions"] == ["http://localhost:8080/*"]
    assert (EXT_DIR / manifest["action"]["default_popup"]).is_file()

    for size in ("16", "32", "48", "128"):
        icon_rel = manifest["icons"][size]
        copied = EXT_DIR / icon_rel
        assert copied.is_file()
        if (ORIGINAL_EXT_DIR / icon_rel).is_file():
            assert _sha256(copied) == _sha256(ORIGINAL_EXT_DIR / icon_rel)


def test_popup_preserves_api_endpoints_storage_keys_and_safe_copy() -> None:
    popup_js = (EXT_DIR / "popup.js").read_text(encoding="utf-8")
    assert "http://localhost:8080/api/scan?url=" in popup_js
    assert "http://localhost:8080/api/policy/discover?url=" in popup_js
    assert "http://localhost:8080/api/policy/analyze?url=" in popup_js
    assert "http://localhost:8080/api/history" in popup_js
    assert "cookielens_scan_" in popup_js
    assert "latestScan" in popup_js
    assert "Spring Boot" not in popup_js
    assert "CookieLens backend is running." in popup_js


def test_cors_allows_extension_for_all_migrated_endpoints() -> None:
    app = create_app(Settings(app_env="test", log_level="WARNING"))
    origin = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"
    endpoints = [
        ("/api/hello", "GET"),
        ("/api/scan", "GET"),
        ("/api/policy/discover", "GET"),
        ("/api/policy/analyze", "GET"),
        ("/api/history", "GET"),
        ("/api/history/1", "DELETE"),
    ]
    with TestClient(app) as client:
        for path, method in endpoints:
            resp = client.options(
                path,
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": method,
                },
            )
            assert resp.status_code == 200
            assert resp.headers.get("access-control-allow-origin") == origin
