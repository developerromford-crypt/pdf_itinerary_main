from typing import Dict, List

DEFAULT_PROVIDER = "openai"
FALLBACK_ORDER = ["anthropic", "gemini", "omniroute"]

AI_PROVIDERS: Dict[str, dict] = {
    "openai": {
        "display_name": "OpenAI",
        "default_model": "gpt-4.1-mini",
        "available_models": [
            "gpt-4.1-mini",
            "gpt-4o-mini",
            "gpt-4.1",
            "gpt-4o",
        ],
        "api_base_url": None,
        "litellm_prefix": "",
    },
    "anthropic": {
        "display_name": "Anthropic Claude",
        "default_model": "claude-3-5-sonnet-latest",
        "available_models": [
            "claude-3-5-sonnet-latest",
            "claude-3-5-haiku-latest",
            "claude-3-7-sonnet-latest",
        ],
        "api_base_url": None,
        "litellm_prefix": "anthropic/",
    },
    "gemini": {
        "display_name": "Google Gemini",
        "default_model": "gemini/gemini-3.5-flash",
        "available_models": [
            "gemini/gemini-3.5-flash",
            "gemini/gemini-flash-latest",
            "gemini/gemini-3.8-flash",
        ],
        "api_base_url": None,
        "litellm_prefix": "",
    },
    "omniroute": {
        "display_name": "OmniRoute Gateway",
        "default_model": "openai/gpt-4o-mini",
        "available_models": [
            "openai/gpt-4o-mini",
            "openai/gpt-4o",
            "anthropic/claude-3-5-sonnet-latest",
            "gemini/gemini-3.8-flash",
        ],
        "api_base_url": "http://localhost:20128/v1",
        "litellm_prefix": "openai/",
    },
}

# Errors that qualify for automatic fallback (rate limits, outages, availability)
RETRYABLE_ERROR_KEYWORDS: List[str] = [
    "rate limit",
    "ratelimit",
    "429",
    "too many requests",
    "service unavailable",
    "503",
    "502",
    "504",
    "500",
    "bad gateway",
    "gateway timeout",
    "timeout",
    "timed out",
    "connection error",
    "apiconnectionerror",
    "overloaded",
    "temporarily unavailable",
    # Provider set-up problems (wrong/missing key, model not available on this provider):
    # the request itself is fine, so another model or provider can answer it.
    "authentication",
    "unauthorized",
    "401",
    "403",
    "permission denied",
    "invalid api key",
    "invalid_api_key",
    "api key not valid",
    "no active credentials",
    "notfounderror",
    "404",
    "model not found",
    "model_not_found",
    "does not exist",
]


def is_fallback_eligible_error(exc: Exception) -> bool:
    """True for rate-limit, outage or availability errors and provider set-up problems (not bad requests)."""
    msg = str(exc).lower()
    exc_name = type(exc).__name__.lower()
    combined = f"{exc_name} {msg}"
    return any(kw in combined for kw in RETRYABLE_ERROR_KEYWORDS)


def mask_api_key(key: str | None) -> str:
    """Return a safe masked representation of an API key for UI display."""
    if not key:
        return ""
    if len(key) <= 8:
        return "****"
    return f"{key[:4]}...{key[-4:]}"
