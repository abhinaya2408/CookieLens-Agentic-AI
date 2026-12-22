"""Automated tests for the FastAPI health endpoint, CORS, and lifecycle."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app


def _make_settings() -> Settings:
    return Settings(
        app_name="CookieLens",
        app_env="test",
        app_host="127.0.0.1",
        app_port=8080,
        log_level="WARNING",
        db_username="test_user",
        db_password="test_password",
        groq_api_key="test_key",
    )


def test_hello_endpoint_exact_parity() -> None:
    app = create_app(_make_settings())

    with TestClient(app) as client:
        response = client.get("/api/hello")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert response.text == "Welcome to CookieLens!"


def test_lifespan_startup_and_shutdown_flags() -> None:
    app = create_app(_make_settings())

    with TestClient(app) as client:
        assert app.state.started is True
        assert app.state.settings.app_port == 8080
        assert client.get("/api/hello").status_code == 200

    assert app.state.started is False


def test_cors_allows_frontend_and_valid_extension_origin() -> None:
    app = create_app(_make_settings())
    allowed_origins = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:8080",
        "chrome-extension://abcdefghijklmnopabcdefghijklmnop",
    ]

    with TestClient(app) as client:
        for origin in allowed_origins:
            response = client.options(
                "/api/hello",
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": "GET",
                },
            )
            assert response.status_code == 200
            assert response.headers.get("access-control-allow-origin") == origin
            assert response.headers.get("access-control-allow-origin") != "*"
            assert "access-control-allow-credentials" not in response.headers


def test_cors_rejects_untrusted_and_malformed_origins() -> None:
    app = create_app(_make_settings())
    disallowed_origins = [
        "https://evil.example.com",
        "http://localhost:3000",
        "chrome-extension://not-a-valid-id",
        "chrome-extension://zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz",
    ]

    with TestClient(app) as client:
        for origin in disallowed_origins:
            response = client.options(
                "/api/hello",
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": "GET",
                },
            )
            assert "access-control-allow-origin" not in response.headers


def test_unhandled_exception_hides_internal_details() -> None:
    app = create_app(_make_settings())

    @app.get("/api/_boom")
    async def boom() -> str:
        raise RuntimeError("sensitive internal detail")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/api/_boom")

    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}
    assert "sensitive internal detail" not in response.text
