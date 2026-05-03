"""Unit-test fixtures — scoped to tests/unit/ only.

Pytest discovers conftest.py based on the test file's path: this file applies
ONLY to tests under `tests/unit/`. E2E tests under `tests/e2e/` are unaffected
and run with the production settings (jitter on, stealth on).

The autouse fixture below sets jitter and stealth env vars to false BEFORE each
unit test runs, then restores them. `get_settings()` is `lru_cache`d, so we
clear the cache around the patch so the next call reads the patched env.
"""

from collections.abc import Iterator

import pytest

from src.config import get_settings


@pytest.fixture(autouse=True)
def _isolate_unit_test_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("HUMAN_JITTER_ENABLED", "false")
    monkeypatch.setenv("STEALTH_ENABLED", "false")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
