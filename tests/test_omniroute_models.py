"""OmniRoute can offer several models: OMNIROUTE_MODELS, with the default model always first."""
from backend.config import Settings


def _settings(**overrides):
    return Settings(**overrides)


def test_models_list_puts_default_first_and_keeps_order():
    s = _settings(OMNIROUTE_DEFAULT_MODEL="model-a", OMNIROUTE_MODELS="model-b, model-c ,, model-a")
    assert s.omniroute_models_list == ["model-a", "model-b", "model-c"]


def test_default_is_added_when_missing_from_list():
    s = _settings(OMNIROUTE_DEFAULT_MODEL="model-a", OMNIROUTE_MODELS="model-b,model-c")
    assert s.omniroute_models_list == ["model-a", "model-b", "model-c"]


def test_empty_setting_gives_only_the_default():
    s = _settings(OMNIROUTE_DEFAULT_MODEL="model-a", OMNIROUTE_MODELS="")
    assert s.omniroute_models_list == ["model-a"]
