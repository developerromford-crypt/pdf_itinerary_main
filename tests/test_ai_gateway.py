from types import SimpleNamespace
from unittest.mock import patch

import pytest

from backend.ai.gateway import AIGateway, encrypt_secret, get_provider_status_list, seed_ai_providers
from backend.models import AIProviderConfig, AIUsageLog


def test_providers_seeded_and_keys_never_exposed(client, db_session):
    seed_ai_providers(db_session)
    cfg = db_session.query(AIProviderConfig).filter_by(provider_name="openai").first()
    cfg.encrypted_api_key = encrypt_secret("sk-supersecretkey123456")
    db_session.commit()

    resp = client.get("/api/ai/providers")
    assert resp.status_code == 200
    providers = resp.json()["providers"]
    names = {p["provider_name"] for p in providers}
    assert {"openai", "anthropic", "gemini", "omniroute"}.issubset(names)

    openai_p = next(p for p in providers if p["provider_name"] == "openai")
    assert openai_p["is_default"] is True
    assert openai_p["has_api_key"] is True
    assert "sk-supersecretkey123456" not in str(resp.json())
    assert openai_p["masked_api_key"] == "sk-s...3456"


def test_switch_default_provider_and_omniroute_config(client):
    resp = client.put(
        "/api/ai/providers/omniroute",
        json={
            "is_default": True,
            "api_base_url": "http://localhost:20128/v1",
            "default_model": "anthropic/claude-3-5-sonnet-latest",
            "api_key": "omni-secret-key-9999",
        },
    )
    assert resp.status_code == 200
    providers = resp.json()["providers"]
    omni = next(p for p in providers if p["provider_name"] == "omniroute")
    assert omni["is_default"] is True
    assert omni["api_base_url"] == "http://localhost:20128/v1"
    assert omni["masked_api_key"] == "omni...9999"


def test_automatic_fallback_only_on_retryable_errors(db_session):
    seed_ai_providers(db_session)
    for name in ("openai", "anthropic"):
        cfg = db_session.query(AIProviderConfig).filter_by(provider_name=name).first()
        cfg.encrypted_api_key = encrypt_secret(f"key-{name}-12345")
    db_session.commit()

    gw = AIGateway(db_session)

    fake_ok = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="Fallback worked"))],
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15),
    )

    # 1. Rate limit (429) on OpenAI's main model: retry with a backup OpenAI model first
    with patch("backend.ai.gateway.litellm.completion", side_effect=[Exception("429 Rate limit exceeded"), fake_ok]):
        res = gw.complete(messages=[{"role": "user", "content": "Hi"}], operation="test")
        openai_cfg = db_session.query(AIProviderConfig).filter_by(provider_name="openai").first()
        backup = next(m for m in openai_cfg.available_models if m != openai_cfg.default_model)
        assert res["provider"] == "openai"
        assert res["model"] == backup
        assert res["fallback_used"] is True

    # 2. Every OpenAI model tried (main + 2 backups) is overloaded: fall back to Anthropic
    busy = Exception("503 Service unavailable: high demand")
    with patch("backend.ai.gateway.litellm.completion", side_effect=[busy, busy, busy, fake_ok]):
        res = gw.complete(messages=[{"role": "user", "content": "Hi"}], operation="test")
        assert res["provider"] == "anthropic"
        assert res["fallback_used"] is True

    # 3. A provider with broken credentials hands over to the next provider at once
    #    (its other models share the same account, so they are not tried)
    no_creds = Exception("AuthenticationError: No active credentials for provider: openai")
    with patch("backend.ai.gateway.litellm.completion", side_effect=[no_creds, fake_ok]):
        res = gw.complete(messages=[{"role": "user", "content": "Hi"}], operation="test")
        assert res["provider"] == "anthropic"

    # 3b. "Credit balance too low" comes as a 400 Bad Request from Anthropic: still hand over to the next provider
    no_credit = Exception('litellm.BadRequestError: AnthropicException - {"error":{"type":"invalid_request_error",'
                          '"message":"Your credit balance is too low to access the Anthropic API."}}')
    with patch("backend.ai.gateway.litellm.completion", side_effect=[no_credit, fake_ok]):
        res = gw.complete(messages=[{"role": "user", "content": "Hi"}], operation="test")
        assert res["provider"] == "anthropic"

    # 4. Non-retryable error (400 Bad Request) should NOT fall back
    with patch("backend.ai.gateway.litellm.completion", side_effect=ValueError("400 Invalid parameter")):
        with pytest.raises(RuntimeError, match="non-retryable"):
            gw.complete(messages=[{"role": "user", "content": "Hi"}], operation="test")

    logs = db_session.query(AIUsageLog).all()
    assert len(logs) == 2 + 4 + 2 + 2 + 1


def test_no_database_transaction_is_held_while_waiting_for_the_ai(db_session):
    """Neon drops connections left idle in a transaction during a slow AI call; release it first."""
    seed_ai_providers(db_session)
    cfg = db_session.query(AIProviderConfig).filter_by(provider_name="openai").first()
    cfg.encrypted_api_key = encrypt_secret("key-openai-12345")
    db_session.commit()
    db_session.query(AIProviderConfig).count()  # opens a read transaction, like loading a chat thread
    assert db_session.in_transaction()

    seen = []
    ok = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))],
        usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1, total_tokens=2),
    )

    def fake_completion(**kwargs):
        seen.append((db_session.in_transaction(), kwargs.get("num_retries")))
        return ok

    with patch("backend.ai.gateway.litellm.completion", side_effect=fake_completion):
        AIGateway(db_session).complete(messages=[{"role": "user", "content": "Hi"}], operation="test")
    assert seen == [(False, 0)]


def test_total_time_budget_stops_further_attempts(db_session, monkeypatch):
    """Vercel ends requests at 300 s, so fallbacks stop once the overall AI budget is used up."""
    seed_ai_providers(db_session)
    for name in ("openai", "anthropic"):
        cfg = db_session.query(AIProviderConfig).filter_by(provider_name=name).first()
        cfg.encrypted_api_key = encrypt_secret(f"key-{name}-12345")
    db_session.commit()

    clock = iter([0.0, 0.0, 0.0, 200.0, 200.0, 230.0, 230.0, 230.0])
    monkeypatch.setattr("backend.ai.gateway.time.perf_counter", lambda: next(clock, 230.0))
    calls = []

    def slow_failure(**kwargs):
        calls.append(kwargs["timeout"])
        raise Exception("503 Service unavailable")

    with patch("backend.ai.gateway.litellm.completion", side_effect=slow_failure):
        with pytest.raises(RuntimeError, match="did not answer in time"):
            AIGateway(db_session).complete(messages=[{"role": "user", "content": "Hi"}], operation="test")
    assert calls[0] == 150  # first attempt gets the normal per-attempt limit
    assert len(calls) == 2 and calls[1] == 40  # second attempt only gets what is left; then it stops
