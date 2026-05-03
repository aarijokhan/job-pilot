class AgentError(Exception):
    """Base class for all agent failures. Maps to HTTP 500 by default (Spec 005)."""


class FieldNotFound(AgentError):
    """A required form field or combobox option could not be located. Maps to 422."""


class LLMError(AgentError):
    """The LLM provider failed (network, auth, model, or empty response).

    Caught and soft-failed in the orchestrator (Spec 003) — never reaches the API
    handler. Open-ended questions are best-effort; partial pre-submit beats 5xx.
    """


class BotBlocked(AgentError):
    """Cloudflare / Turnstile / hCaptcha / honeypot detection fired. Maps to 503.

    Spec 005 declares the class and wires the 503 mapping; detection logic
    (which page-title or body markers count as a signal) is a future-spec hook.
    """

    def __init__(self, signal: str) -> None:
        self.signal = signal
        super().__init__(f"bot detection fired: {signal}")
