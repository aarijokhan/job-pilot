"""Unit tests for `LLMClient` cache behavior using a fake provider.

No real LLM calls — the fake provider just counts invocations and returns a
deterministic response. The real-LLM eyeball gate (gate 4) lives outside the
test suite because the assertion ("the answer doesn't hallucinate") isn't
machine-checkable.
"""

import pytest

from src.agent.llm import LLMClient, _trim_to_word_limit
from src.api.schemas import Applicant


class FakeProvider:
    def __init__(self) -> None:
        self.calls = 0
        self.last_prompt: str | None = None
        self.last_max_tokens: int | None = None

    async def complete(self, prompt: str, *, max_tokens: int) -> str:
        self.calls += 1
        self.last_prompt = prompt
        self.last_max_tokens = max_tokens
        return f"Mock answer #{self.calls}."


def _applicant(first: str = "Jane", last: str = "Doe") -> Applicant:
    return Applicant(
        first_name=first,
        last_name=last,
        email="jane@example.com",
        phone="+15551234567",
    )


@pytest.mark.asyncio
async def test_cache_hits_for_identical_args() -> None:
    provider = FakeProvider()
    client = LLMClient(provider)
    a1 = await client.answer_question("Why us?", _applicant())
    a2 = await client.answer_question("Why us?", _applicant())
    assert a1 == a2
    assert provider.calls == 1


@pytest.mark.asyncio
async def test_cache_misses_when_question_differs() -> None:
    provider = FakeProvider()
    client = LLMClient(provider)
    await client.answer_question("Why us?", _applicant())
    await client.answer_question("Tell us about yourself.", _applicant())
    assert provider.calls == 2


@pytest.mark.asyncio
async def test_cache_misses_when_applicant_differs() -> None:
    provider = FakeProvider()
    client = LLMClient(provider)
    await client.answer_question("Why us?", _applicant(first="Jane"))
    await client.answer_question("Why us?", _applicant(first="John"))
    assert provider.calls == 2


@pytest.mark.asyncio
async def test_max_words_propagates_to_token_budget() -> None:
    provider = FakeProvider()
    client = LLMClient(provider)
    await client.answer_question("Tell us about yourself.", _applicant(), max_words=200)
    # Prompt template includes the cap so the model sees it directly.
    assert provider.last_prompt is not None
    assert "under 200 words" in provider.last_prompt
    # Token budget is 2x the word cap to leave headroom.
    assert provider.last_max_tokens == 400


def test_trim_walks_back_to_sentence_boundary() -> None:
    text = "First sentence. Second sentence. Third sentence."
    # 6 words. max_words=4 → take "First sentence. Second" then walk back to
    # the period after "First sentence".
    assert _trim_to_word_limit(text, max_words=4) == "First sentence."


def test_trim_passes_through_when_under_limit() -> None:
    text = "Short answer."
    assert _trim_to_word_limit(text, max_words=10) == text


def test_trim_falls_through_to_hard_cut_with_no_terminator() -> None:
    text = " ".join(["alpha"] * 200)
    result = _trim_to_word_limit(text, max_words=50)
    assert len(result.split()) == 50
