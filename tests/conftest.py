"""Shared pytest fixtures for CookieLens tests."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from backend.config import clear_settings_cache


@pytest.fixture(autouse=True)
def reset_settings_cache() -> Iterator[None]:
    """Ensure cached settings never leak across tests."""
    clear_settings_cache()
    yield
    clear_settings_cache()
