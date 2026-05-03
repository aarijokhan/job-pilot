"""Human-behavior helpers — randomized typing delay, pauses, and scroll-then-click.

Centralizes the three "look human" mechanics so the adapter stays free of
timing decisions. All randomization is gated on `settings.human_jitter_enabled`;
when disabled, typing collapses to a deterministic 20ms-per-char cadence and
pauses become no-ops. Unit tests disable jitter via `tests/unit/conftest.py`
to keep timing deterministic; e2e tests run with jitter on.

Scroll-into-view is correctness, not jitter — both branches always scroll
before clicking, so tall forms don't fail-silent on off-viewport elements.
"""

import asyncio
import random
from typing import Any

from playwright.async_api import Locator
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from src.config import get_settings

_SCROLL_INTO_VIEW_TIMEOUT_MS = 2_000

_DETERMINISTIC_DELAY_MS = 20


async def type_with_jitter(
    locator: Locator, text: str, *, timeout_ms: int | None = None
) -> None:
    """Type `text` into `locator` with per-character randomized delay.

    Jitter on: each char is typed via a single-char `press_sequentially` call
    preceded by an `asyncio.sleep` drawn from
    `[human_delay_min_ms, human_delay_max_ms]`. Two reasons for this shape over
    the more obvious `locator.press(ch, delay=N)`:
      1. `press()` rejects multi-byte characters (em-dash, unicode, etc.) —
         LLM-generated answers routinely contain them.
      2. `press()`'s `delay` is keystroke-hold duration, NOT inter-stroke gap.
         Inter-stroke gap is what produces the human-shaped cadence.

    Jitter off: collapses to one `press_sequentially(text, delay=20)` call.
    Faster (single round-trip) and timing-deterministic for unit tests.

    `timeout_ms` is forwarded to `press_sequentially` in the disabled path so
    long-answer typing (`fill_open_question`'s 60s budget) doesn't trip
    Playwright's 15s default. Per-char typing in the enabled path doesn't need
    it — each call is a single char.
    """
    settings = get_settings()
    if not settings.human_jitter_enabled:
        kwargs: dict[str, Any] = {"delay": _DETERMINISTIC_DELAY_MS}
        if timeout_ms is not None:
            kwargs["timeout"] = timeout_ms
        await locator.press_sequentially(text, **kwargs)
        return
    for ch in text:
        delay_ms = random.randint(
            settings.human_delay_min_ms, settings.human_delay_max_ms
        )
        await asyncio.sleep(delay_ms / 1000)
        await locator.press_sequentially(ch)


async def human_pause() -> None:
    """Sleep for a small randomized interval to mimic between-action think time.

    No-op when jitter is disabled. Bounded by `human_pause_min_ms` /
    `human_pause_max_ms`. Called between distinct form interactions where
    real humans would naturally pause (after a section, before upload).
    """
    settings = get_settings()
    if not settings.human_jitter_enabled:
        return
    delay_ms = random.randint(settings.human_pause_min_ms, settings.human_pause_max_ms)
    await asyncio.sleep(delay_ms / 1000)


async def scroll_into_view_then_click(locator: Locator) -> None:
    """Try a brief explicit scroll-into-view, then click.

    Playwright's `click()` already scrolls implicitly as part of actionability
    checks, so this helper is *additive* — the explicit pre-scroll improves
    visual cadence on tall forms (the field is centered before the click
    happens) and doesn't change correctness. The pre-scroll is bounded at 2s
    and tolerates timeout: on iframe-embedded forms (e.g. Tucows) the inner
    document can fail the "element stable" check while still being clickable,
    so we let `click()` do its own actionability rather than abort.

    Both phases always run regardless of jitter setting — scroll-into-view is
    correctness/cadence, not jitter.
    """
    try:
        await locator.scroll_into_view_if_needed(timeout=_SCROLL_INTO_VIEW_TIMEOUT_MS)
    except PlaywrightTimeoutError:
        pass
    await locator.click()
