"""Automated tests for environment-based application configuration."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.config import CHROME_EXTENSION_ORIGIN_REGEX, Settings, load_settings

CONFIG_ENV_KEYS = (
    "APP_NAME",
    "APP_ENV",
    "APP_HOST",
    "APP_PORT",
    "LOG_LEVEL",
    "DB_HOST",
    "DB_PORT",
    "DB_NAME",
    "DB_TEST_NAME",
    "DB_USERNAME",
    "DB_PASSWORD",
    "GROQ_API_KEY",
    "GROQ_MODEL",
    "GROQ_API_URL",
    "CORS_ORIGINS",
    "CORS_ALLOW_EXTENSION_ORIGINS",
)


def _clear_config_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in CONFIG_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def test_default_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_config_env(monkeypatch)
    settings = load_settings(load_dotenv_file=False)

    assert settings.app_name == "CookieLens"
    assert settings.app_host == "127.0.0.1"
    assert settings.app_port == 8080
    assert settings.db_host == "localhost"
    assert settings.db_port == 3306
    assert settings.db_name == "cookielens"
    assert settings.db_test_name == "cookielens_test"
    assert settings.db_username == ""
    assert settings.db_password == ""
    assert settings.groq_api_key == ""
    assert settings.groq_model == "openai/gpt-oss-20b"
    assert settings.is_groq_configured is False
    assert settings.cors_origin_regex == CHROME_EXTENSION_ORIGIN_REGEX


def test_load_settings_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_config_env(monkeypatch)
    monkeypatch.setenv("DB_HOST", "db.internal")
    monkeypatch.setenv("DB_PORT", "3307")
    monkeypatch.setenv("DB_NAME", "cookielens_prod")
    monkeypatch.setenv("DB_TEST_NAME", "cookielens_ci")
    monkeypatch.setenv("DB_USERNAME", "cl_user")
    monkeypatch.setenv("DB_PASSWORD", "p@ss:word/123")
    monkeypatch.setenv("GROQ_API_KEY", "test-placeholder-key")
    monkeypatch.setenv("GROQ_MODEL", "llama-3.3-70b-versatile")
    monkeypatch.setenv("APP_PORT", "9090")
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:5173/, http://localhost:8080")
    monkeypatch.setenv("CORS_ALLOW_EXTENSION_ORIGINS", "false")

    settings = load_settings(load_dotenv_file=False)

    assert settings.db_host == "db.internal"
    assert settings.db_port == 3307
    assert settings.db_name == "cookielens_prod"
    assert settings.db_test_name == "cookielens_ci"
    assert settings.app_port == 9090
    assert settings.is_groq_configured is True
    assert settings.cors_origins == ["http://localhost:5173", "http://localhost:8080"]
    assert settings.cors_origin_regex is None
    assert settings.database_url.startswith("mysql+pymysql://cl_user:")
    assert "/cookielens_prod" in settings.database_url
    assert "/cookielens_ci" in settings.test_database_url
    assert "p%40ss%3Aword%2F123" in settings.database_url


def test_load_dotenv_does_not_override_existing_env(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _clear_config_env(monkeypatch)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "DB_HOST=dotenv-host\nGROQ_MODEL=dotenv-model\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("DB_HOST", "os-host")

    settings = load_settings(env_file=env_file, load_dotenv_file=True)

    assert settings.db_host == "os-host"
    assert settings.groq_model == "dotenv-model"


def test_safe_summary_redacts_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_config_env(monkeypatch)
    secret_db = "super-secret-db-password"
    secret_groq = "super-secret-groq-key"
    monkeypatch.setenv("DB_USERNAME", "cl_user")
    monkeypatch.setenv("DB_PASSWORD", secret_db)
    monkeypatch.setenv("GROQ_API_KEY", secret_groq)

    settings = load_settings(load_dotenv_file=False)
    summary_text = repr(settings.safe_summary())

    assert secret_db not in summary_text
    assert secret_groq not in summary_text
    assert secret_db not in repr(settings)
    assert secret_groq not in repr(settings)
    assert settings.safe_summary()["groq_configured"] is True
    assert settings.safe_summary()["db_credentials_configured"] is True


@pytest.mark.parametrize("env_key,bad_value", [("DB_PORT", "abc"), ("APP_PORT", "70000"), ("DB_PORT", "0")])
def test_invalid_ports_raise_value_error(
    monkeypatch: pytest.MonkeyPatch,
    env_key: str,
    bad_value: str,
) -> None:
    _clear_config_env(monkeypatch)
    monkeypatch.setenv(env_key, bad_value)

    with pytest.raises(ValueError):
        load_settings(load_dotenv_file=False)


def test_wildcard_cors_rejected() -> None:
    with pytest.raises(ValueError, match="Wildcard"):
        Settings(cors_origins=["*"])


def test_wildcard_cors_env_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_config_env(monkeypatch)
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:5173,*")

    with pytest.raises(ValueError, match="Wildcard"):
        load_settings(load_dotenv_file=False)
