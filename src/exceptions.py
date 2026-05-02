class AgentError(Exception):
    """Base class for all agent failures. HTTP-status mapping arrives in Spec 005."""


class FieldNotFound(AgentError):
    """A required form field or combobox option could not be located."""


class LLMError(AgentError):
    """The LLM provider failed (network, auth, model, or empty response)."""
