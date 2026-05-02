"""Provider-agnostic LLM client for open-ended question answering.

Held on `app.state.llm_client` for the lifetime of the Uvicorn process so the
in-memory response cache survives across requests within one run. The cache
key is `(sha256(question), sha256(applicant_payload))` — a payload edit
invalidates correctly; the model name is intentionally NOT in the key, so a
mid-process model swap returns stale answers until restart (acceptable for v1).

The prompt template is universal — one shape parameterised by `max_words` —
and includes a "do not invent specifics" guard that suppresses fabricated
employers, dates, and projects. Verified manually before locking in (gate 4).
"""

import hashlib
from typing import Protocol

from anthropic import AsyncAnthropic
from openai import AsyncOpenAI

from src.api.schemas import Applicant
from src.config import Settings
from src.exceptions import LLMError

PROMPT_TEMPLATE = (
    "You are filling out a job application as {first} {last}.\n"
    "Answer the following question concisely (under {max_words} words). Be "
    "specific, honest, and avoid filler. Do not invent specific employers, "
    "dates, or projects.\n\n"
    "Question: {question}\n\n"
    "Answer:"
)


class LLMProvider(Protocol):
    async def complete(self, prompt: str, *, max_tokens: int) -> str: ...


class AnthropicProvider:
    def __init__(self, api_key: str, model: str) -> None:
        self._client = AsyncAnthropic(api_key=api_key)
        self._model = model

    async def complete(self, prompt: str, *, max_tokens: int) -> str:
        try:
            resp = await self._client.messages.create(
                model=self._model,
                max_tokens=max_tokens,
                messages=[{"role": "user", "content": prompt}],
            )
        except Exception as err:
            raise LLMError(f"anthropic call failed: {err}") from err
        if not resp.content:
            raise LLMError("anthropic returned empty content")
        block = resp.content[0]
        text = getattr(block, "text", None)
        if not isinstance(text, str) or not text:
            raise LLMError(f"anthropic block had no text: {block!r}")
        return text


class OpenAIProvider:
    def __init__(self, api_key: str, model: str) -> None:
        self._client = AsyncOpenAI(api_key=api_key)
        self._model = model

    async def complete(self, prompt: str, *, max_tokens: int) -> str:
        try:
            resp = await self._client.chat.completions.create(
                model=self._model,
                max_tokens=max_tokens,
                messages=[{"role": "user", "content": prompt}],
            )
        except Exception as err:
            raise LLMError(f"openai call failed: {err}") from err
        if not resp.choices:
            raise LLMError("openai returned no choices")
        text = resp.choices[0].message.content
        if not text:
            raise LLMError("openai returned empty content")
        return text


def make_provider(settings: Settings) -> LLMProvider:
    """Construct the provider configured by `LLM_PROVIDER`.

    Raises `LLMError` for an unknown provider or a missing API key — caught at
    the orchestrator level so a misconfigured LLM degrades to
    `questions_answered=0` rather than aborting the whole run.
    """
    if settings.llm_provider == "anthropic":
        if not settings.anthropic_api_key:
            raise LLMError("LLM_PROVIDER=anthropic but ANTHROPIC_API_KEY is unset")
        return AnthropicProvider(settings.anthropic_api_key, settings.llm_model)
    if settings.llm_provider == "openai":
        if not settings.openai_api_key:
            raise LLMError("LLM_PROVIDER=openai but OPENAI_API_KEY is unset")
        return OpenAIProvider(settings.openai_api_key, settings.llm_model)
    raise LLMError(f"unknown LLM_PROVIDER={settings.llm_provider!r}")


def _hash(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def _trim_to_word_limit(text: str, max_words: int) -> str:
    """Truncate to the nearest sentence boundary at-or-before `max_words`.

    LLMs occasionally exceed the in-prompt limit. We enforce the cap post-hoc
    and walk back to the last `.`/`!`/`?` so we don't cut mid-sentence. If no
    terminator is found, we accept a hard word-boundary cut.
    """
    words = text.split()
    if len(words) <= max_words:
        return text
    truncated = " ".join(words[:max_words])
    for terminator in (". ", "! ", "? "):
        idx = truncated.rfind(terminator)
        if idx > 0:
            return truncated[: idx + 1]
    return truncated


class LLMClient:
    def __init__(self, provider: LLMProvider) -> None:
        self._provider = provider
        self._cache: dict[tuple[str, str], str] = {}

    async def answer_question(
        self, question: str, applicant: Applicant, *, max_words: int = 120
    ) -> str:
        cache_key = (_hash(question), _hash(applicant.model_dump_json()))
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        prompt = PROMPT_TEMPLATE.format(
            first=applicant.first_name,
            last=applicant.last_name,
            max_words=max_words,
            question=question,
        )
        # ~0.75 words per token average; double the word budget for headroom.
        max_tokens = max_words * 2
        raw = await self._provider.complete(prompt, max_tokens=max_tokens)
        answer = _trim_to_word_limit(raw.strip(), max_words)
        self._cache[cache_key] = answer
        return answer
