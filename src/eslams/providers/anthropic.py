"""Anthropic provider metadata."""

from eslams.providers.capabilities import ModelCapabilities

PROVIDER_ID = "anthropic"
API_KEY_ENV = "ANTHROPIC_API_KEY"
MESSAGES_ENDPOINT = "https://api.anthropic.com/v1/messages"


def output_limit(record: ModelCapabilities, operator_limit: int | None) -> int:
    """Resolve Anthropic's required max_tokens without guessing a model limit."""
    if operator_limit is not None:
        return operator_limit
    if record.max_output_tokens is None or not record.sources:
        raise ValueError(
            "Anthropic requires max_tokens. Supply --max-output-tokens or a verified "
            "capability record."
        )
    return record.max_output_tokens
