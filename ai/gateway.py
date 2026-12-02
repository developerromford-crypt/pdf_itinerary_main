from backend.ai.providers import (
    AI_PROVIDERS,
    DEFAULT_PROVIDER,
    FALLBACK_ORDER
)


def get_available_providers():

    return {
        "default_provider": DEFAULT_PROVIDER,
        "fallback_order": FALLBACK_ORDER,
        "providers": AI_PROVIDERS
    }