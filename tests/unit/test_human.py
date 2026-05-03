"""Unit tests for `src/agent/human.py` — typing jitter, pause, scroll-then-click.

The autouse conftest fixture sets `HUMAN_JITTER_ENABLED=false` for every unit
test by default. Tests in this file that need jitter ON use the local
`enable_jitter_tight_bounds` fixture, which sets the bounds to `[10, 12]` ms
so the statistical assertions are essentially deterministic without losing the
randomness path coverage.
"""

import time
from collections.abc import Iterator
from unittest.mock import AsyncMock

import pytest

from src.agent import human
from src.config import get_settings


@pytest.fixture
def enable_jitter_tight_bounds(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("HUMAN_JITTER_ENABLED", "true")
    monkeypatch.setenv("HUMAN_DELAY_MIN_MS", "10")
    monkeypatch.setenv("HUMAN_DELAY_MAX_MS", "12")
    monkeypatch.setenv("HUMAN_PAUSE_MIN_MS", "30")
    monkeypatch.setenv("HUMAN_PAUSE_MAX_MS", "40")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


# type_with_jitter ────────────────────────────────────────────────────────────


async def test_type_with_jitter_disabled_uses_press_sequentially_with_fixed_delay() -> None:
    locator = AsyncMock()
    await human.type_with_jitter(locator, "hello")
    locator.press_sequentially.assert_awaited_once_with("hello", delay=20)
    locator.press.assert_not_awaited()


async def test_type_with_jitter_disabled_forwards_timeout_when_supplied() -> None:
    locator = AsyncMock()
    await human.type_with_jitter(locator, "hello", timeout_ms=60_000)
    locator.press_sequentially.assert_awaited_once_with("hello", delay=20, timeout=60_000)


async def test_type_with_jitter_enabled_types_each_char_individually_with_inter_stroke_delay(
    enable_jitter_tight_bounds: None,
) -> None:
    locator = AsyncMock()
    started = time.monotonic()
    await human.type_with_jitter(locator, "hi there")
    elapsed_ms = (time.monotonic() - started) * 1000
    # 8 chars (incl space) → 8 single-char press_sequentially calls. Each call
    # types just that one char (handles multi-byte chars correctly, unlike
    # locator.press which rejects them).
    assert locator.press_sequentially.await_count == 8
    locator.press.assert_not_awaited()
    for call in locator.press_sequentially.await_args_list:
        typed_text = call.args[0]
        assert len(typed_text) == 1, f"expected single-char call, got {typed_text!r}"
    # Inter-stroke delay is in [10, 12] ms, so 8 chars is in [80, 96] ms of
    # sleep before the press_sequentially overhead. Lower bound is meaningful;
    # upper bound is generous to absorb scheduler latency on mock awaits.
    assert 70 <= elapsed_ms <= 300, f"elapsed {elapsed_ms}ms outside expected window"


async def test_type_with_jitter_enabled_handles_multibyte_characters(
    enable_jitter_tight_bounds: None,
) -> None:
    """Regression: locator.press() rejects em-dashes and other multi-byte chars.

    The single-char press_sequentially path handles arbitrary text. This test
    is the load-bearing assertion for the LLM-output typing path: a Tucows
    e2e dropped on a "—" produced by Claude before the per-char approach was
    fixed.
    """
    locator = AsyncMock()
    await human.type_with_jitter(locator, "a — b")
    # 5 chars including the em-dash and surrounding spaces.
    assert locator.press_sequentially.await_count == 5
    typed = [call.args[0] for call in locator.press_sequentially.await_args_list]
    assert typed == ["a", " ", "—", " ", "b"]


# human_pause ─────────────────────────────────────────────────────────────────


async def test_human_pause_no_op_when_disabled() -> None:
    started = time.monotonic()
    await human.human_pause()
    elapsed_ms = (time.monotonic() - started) * 1000
    assert elapsed_ms < 5, f"pause should be a no-op, took {elapsed_ms}ms"


async def test_human_pause_sleeps_within_bounds(
    enable_jitter_tight_bounds: None,
) -> None:
    started = time.monotonic()
    await human.human_pause()
    elapsed_ms = (time.monotonic() - started) * 1000
    # Bounds are [30, 40] ms; allow generous slack on the upper end for asyncio
    # scheduler latency. The lower bound is the meaningful one — guarantees we
    # actually slept.
    assert 25 <= elapsed_ms <= 200, f"elapsed {elapsed_ms}ms outside expected window"


# scroll_into_view_then_click ────────────────────────────────────────────────


async def test_scroll_into_view_then_click_calls_scroll_then_click_in_order() -> None:
    order: list[str] = []
    locator = AsyncMock()

    async def _scroll(*args: object, **kwargs: object) -> None:
        order.append("scroll")

    async def _click(*args: object, **kwargs: object) -> None:
        order.append("click")

    locator.scroll_into_view_if_needed = AsyncMock(side_effect=_scroll)
    locator.click = AsyncMock(side_effect=_click)

    await human.scroll_into_view_then_click(locator)
    assert order == ["scroll", "click"]


async def test_scroll_into_view_then_click_runs_even_when_jitter_disabled() -> None:
    """Scroll-into-view is correctness, not jitter. Both calls fire regardless."""
    locator = AsyncMock()
    await human.scroll_into_view_then_click(locator)
    locator.scroll_into_view_if_needed.assert_awaited_once()
    locator.click.assert_awaited_once()
