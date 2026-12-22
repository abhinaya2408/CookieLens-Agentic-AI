"""Environment-based configuration for CookieLens Agentic AI."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.engine import URL

DEFAULT_CORS_ORIGINS: tuple[str, ...] = (
    "http://localhost:8080",
    "http://127.0.0.1:8080",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
)

# Chrome extension IDs consist of 32 lowercase characters from 'a' to 'p'.
CHROME_EXTENSION_ORIGIN_REGEX = r"^chrome-extension://[a-p]{32}$"

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV_FILE = PROJECT_ROOT / ".env"


def _parse_bool(value: str | bool | None, default: bool = False) -> bool:
    """Parse common truthy/falsy strings from environment variables."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"Invalid boolean environment value: {value!r}")


def _parse_int(value: str | None, default: int, field_name: str) -> int:
    """Parse an integer environment variable with a clear error message."""
    if value is None or value.strip() == "":
        return default
    try:
        return int(value.strip())
    except ValueError as exc:
        raise ValueError(f"{field_name} must be an integer, got {value!r}") from exc


def _parse_float(value: str | None, default: float, field_name: str) -> float:
    """Parse a float environment variable with a clear error message."""
    if value is None or value.strip() == "":
        return default
    try:
        return float(value.strip())
    except ValueError as exc:
        raise ValueError(f"{field_name} must be a number, got {value!r}") from exc


def _parse_origins(raw: str | None) -> list[str]:
    """Parse a comma-separated list of explicit CORS origins."""
    if raw is None or raw.strip() == "":
        return list(DEFAULT_CORS_ORIGINS)
    origins = [origin.strip().rstrip("/") for origin in raw.split(",") if origin.strip()]
    if "*" in origins:
        raise ValueError("Wildcard '*' CORS origin is not allowed.")
    return origins


class Settings(BaseModel):
    """Application settings loaded from environment variables."""

    app_name: str = "CookieLens"
    app_env: str = "development"
    app_host: str = "127.0.0.1"
    app_port: int = Field(default=8080, ge=1, le=65535)
    log_level: str = "INFO"

    db_host: str = "localhost"
    db_port: int = Field(default=3306, ge=1, le=65535)
    db_name: str = "cookielens"
    db_test_name: str = "cookielens_test"
    db_username: str = ""
    db_password: str = Field(default="", repr=False)
    db_pool_size: int = Field(default=5, ge=1, le=100)
    db_max_overflow: int = Field(default=10, ge=0, le=200)
    db_pool_timeout: int = Field(default=30, ge=1, le=300)
    db_pool_recycle: int = Field(default=1800, ge=0)
    db_connect_timeout: int = Field(default=10, ge=1, le=120)
    db_echo: bool = False

    groq_api_key: str = Field(default="", repr=False)
    groq_model: str = "openai/gpt-oss-20b"
    groq_api_url: str = "https://api.groq.com/openai/v1/chat/completions"
    groq_timeout_seconds: float = Field(default=30.0, ge=1.0, le=120.0)
    groq_max_retries: int = Field(default=2, ge=0, le=5)
    groq_temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    groq_retry_base_delay_seconds: float = Field(default=1.0, ge=0.0, le=30.0)

    browser_navigation_timeout_ms: int = Field(default=30000, ge=1000, le=120000)
    browser_default_timeout_ms: int = Field(default=15000, ge=1000, le=120000)
    browser_max_requests_per_page: int = Field(default=200, ge=10, le=2000)
    browser_max_concurrent_contexts: int = Field(default=2, ge=1, le=16)

    cors_origins: list[str] = Field(default_factory=lambda: list(DEFAULT_CORS_ORIGINS))
    cors_allow_extension_origins: bool = True

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        normalized = value.strip().upper()
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        if normalized not in allowed:
            raise ValueError(f"LOG_LEVEL must be one of {sorted(allowed)}, got {value!r}")
        return normalized

    @field_validator("cors_origins")
    @classmethod
    def validate_cors_origins(cls, value: list[str]) -> list[str]:
        normalized = [origin.strip().rstrip("/") for origin in value if origin.strip()]
        if "*" in normalized:
            raise ValueError("Wildcard '*' CORS origin is not allowed.")
        return normalized

    @property
    def cors_origin_regex(self) -> str | None:
        """Regex allowing Chrome extension origins when enabled."""
        return CHROME_EXTENSION_ORIGIN_REGEX if self.cors_allow_extension_origins else None

    @property
    def is_groq_configured(self) -> bool:
        """Whether required Groq API settings are present."""
        return bool(self.groq_api_key.strip() and self.groq_model.strip())

    def _build_mysql_url(self, database: str) -> str:
        url = URL.create(
            drivername="mysql+pymysql",
            username=self.db_username or None,
            password=self.db_password or None,
            host=self.db_host,
            port=self.db_port,
            database=database,
        )
        return url.render_as_string(hide_password=False)

    @property
    def database_url(self) -> str:
        """SQLAlchemy MySQL connection URL for the primary database."""
        return self._build_mysql_url(self.db_name)

    @property
    def test_database_url(self) -> str:
        """SQLAlchemy MySQL connection URL for the isolated test database."""
        return self._build_mysql_url(self.db_test_name)

    def safe_summary(self) -> dict[str, Any]:
        """Return non-sensitive settings metadata safe for structured logs."""
        return {
            "app_name": self.app_name,
            "app_env": self.app_env,
            "app_host": self.app_host,
            "app_port": self.app_port,
            "log_level": self.log_level,
            "db_target": f"{self.db_host}:{self.db_port}/{self.db_name}",
            "db_credentials_configured": bool(self.db_username.strip()),
            "db_pool_size": self.db_pool_size,
            "db_max_overflow": self.db_max_overflow,
            "groq_configured": self.is_groq_configured,
            "groq_model": self.groq_model,
            "groq_timeout_seconds": self.groq_timeout_seconds,
            "groq_max_retries": self.groq_max_retries,
            "browser_navigation_timeout_ms": self.browser_navigation_timeout_ms,
            "browser_max_requests_per_page": self.browser_max_requests_per_page,
            "cors_origins": self.cors_origins,
            "cors_allow_extension_origins": self.cors_allow_extension_origins,
        }


def load_settings(
    env_file: str | Path | None = None,
    *,
    load_dotenv_file: bool = True,
) -> Settings:
    """Load application settings from `.env` (if present) and process environment."""
    if load_dotenv_file:
        target_env = Path(env_file) if env_file is not None else DEFAULT_ENV_FILE
        if target_env.is_file():
            load_dotenv(dotenv_path=target_env, override=False)

    return Settings(
        app_name=os.getenv("APP_NAME", "CookieLens").strip() or "CookieLens",
        app_env=os.getenv("APP_ENV", "development").strip() or "development",
        app_host=os.getenv("APP_HOST", "127.0.0.1").strip() or "127.0.0.1",
        app_port=_parse_int(os.getenv("APP_PORT"), 8080, "APP_PORT"),
        log_level=os.getenv("LOG_LEVEL", "INFO"),
        db_host=os.getenv("DB_HOST", "localhost").strip() or "localhost",
        db_port=_parse_int(os.getenv("DB_PORT"), 3306, "DB_PORT"),
        db_name=os.getenv("DB_NAME", "cookielens").strip() or "cookielens",
        db_test_name=os.getenv("DB_TEST_NAME", "cookielens_test").strip() or "cookielens_test",
        db_username=os.getenv("DB_USERNAME", ""),
        db_password=os.getenv("DB_PASSWORD", ""),
        db_pool_size=_parse_int(os.getenv("DB_POOL_SIZE"), 5, "DB_POOL_SIZE"),
        db_max_overflow=_parse_int(os.getenv("DB_MAX_OVERFLOW"), 10, "DB_MAX_OVERFLOW"),
        db_pool_timeout=_parse_int(os.getenv("DB_POOL_TIMEOUT"), 30, "DB_POOL_TIMEOUT"),
        db_pool_recycle=_parse_int(os.getenv("DB_POOL_RECYCLE"), 1800, "DB_POOL_RECYCLE"),
        db_connect_timeout=_parse_int(os.getenv("DB_CONNECT_TIMEOUT"), 10, "DB_CONNECT_TIMEOUT"),
        db_echo=_parse_bool(os.getenv("DB_ECHO"), default=False),
        groq_api_key=os.getenv("GROQ_API_KEY", ""),
        groq_model=os.getenv("GROQ_MODEL", "openai/gpt-oss-20b").strip() or "openai/gpt-oss-20b",
        groq_api_url=(
            os.getenv("GROQ_API_URL", "https://api.groq.com/openai/v1/chat/completions").strip()
            or "https://api.groq.com/openai/v1/chat/completions"
        ),
        groq_timeout_seconds=_parse_float(
            os.getenv("GROQ_TIMEOUT_SECONDS"),
            30.0,
            "GROQ_TIMEOUT_SECONDS",
        ),
        groq_max_retries=_parse_int(
            os.getenv("GROQ_MAX_RETRIES"),
            2,
            "GROQ_MAX_RETRIES",
        ),
        groq_temperature=_parse_float(
            os.getenv("GROQ_TEMPERATURE"),
            0.2,
            "GROQ_TEMPERATURE",
        ),
        groq_retry_base_delay_seconds=_parse_float(
            os.getenv("GROQ_RETRY_BASE_DELAY_SECONDS"),
            1.0,
            "GROQ_RETRY_BASE_DELAY_SECONDS",
        ),
        browser_navigation_timeout_ms=_parse_int(
            os.getenv("BROWSER_NAVIGATION_TIMEOUT_MS"),
            30000,
            "BROWSER_NAVIGATION_TIMEOUT_MS",
        ),
        browser_default_timeout_ms=_parse_int(
            os.getenv("BROWSER_DEFAULT_TIMEOUT_MS"),
            15000,
            "BROWSER_DEFAULT_TIMEOUT_MS",
        ),
        browser_max_requests_per_page=_parse_int(
            os.getenv("BROWSER_MAX_REQUESTS_PER_PAGE"),
            200,
            "BROWSER_MAX_REQUESTS_PER_PAGE",
        ),
        browser_max_concurrent_contexts=_parse_int(
            os.getenv("BROWSER_MAX_CONCURRENT_CONTEXTS"),
            2,
            "BROWSER_MAX_CONCURRENT_CONTEXTS",
        ),
        cors_origins=_parse_origins(os.getenv("CORS_ORIGINS")),
        cors_allow_extension_origins=_parse_bool(
            os.getenv("CORS_ALLOW_EXTENSION_ORIGINS"),
            default=True,
        ),
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached singleton Settings loaded from environment."""
    return load_settings()


def clear_settings_cache() -> None:
    """Clear the cached Settings instance (useful in tests)."""
    get_settings.cache_clear()
