"""chat_generate_or_propose_changes with the AI gateway stubbed (no network)."""
import json
from unittest.mock import patch

from backend.ai.itinerary_ai import chat_generate_or_propose_changes

DRAFT = {"title": "Thailand 5D", "destination_country": "Thailand", "days": [{"day_number": 1, "title": "Arrive"}]}


def _gateway_returning(content):
    return {"content": content, "provider": "gemini", "model": "gemini/test", "fallback_used": False, "usage": {}}


def test_detailed_reply_and_draft_are_returned(db_session):
    content = json.dumps({"reply": "## Trip overview\n- Bangkok 2 nights", "proposed_itinerary": DRAFT})
    with patch("backend.ai.itinerary_ai.AIGateway.complete", return_value=_gateway_returning("Sure!\n" + content)) as complete:
        res = chat_generate_or_propose_changes(db_session, "New enquiry intake: Thailand", [])
    assert res["reply"].startswith("## Trip overview")
    assert res["proposed_itinerary"] == DRAFT
    sent = complete.call_args.kwargs["messages"]
    assert "Day-by-day plan" in sent[0]["content"] and "Suggestions" in sent[0]["content"]
    assert "no draft itinerary yet" in sent[1]["content"]


def test_follow_up_sends_current_draft_and_question_returns_no_draft(db_session):
    content = json.dumps({"reply": "Yes, visa on arrival.", "proposed_itinerary": None})
    with patch("backend.ai.itinerary_ai.AIGateway.complete", return_value=_gateway_returning(content)) as complete:
        res = chat_generate_or_propose_changes(
            db_session, "Visa?", [{"role": "user", "content": "hi"}], existing_itinerary=DRAFT
        )
    assert res["proposed_itinerary"] is None
    assert "Thailand 5D" in complete.call_args.kwargs["messages"][1]["content"]


def test_ai_unavailable_gives_honest_message_without_fake_itinerary(db_session):
    with patch("backend.ai.itinerary_ai.AIGateway.complete", side_effect=RuntimeError("All providers failed")):
        res = chat_generate_or_propose_changes(db_session, "Thailand 5 nights", [])
    assert res["proposed_itinerary"] is None
    assert "no AI service could answer" in res["reply"]


def test_no_openai_credits_is_explained_and_other_models_are_not_tried(db_session):
    """OpenAI 'no credits' affects every OpenAI model: go straight to the next provider and say why in plain words."""
    from backend.ai.gateway import AIGateway, encrypt_secret, seed_ai_providers
    from backend.models import AIProviderConfig

    seed_ai_providers(db_session)
    for cfg in db_session.query(AIProviderConfig).all():
        cfg.encrypted_api_key = None
        cfg.is_default = cfg.provider_name == "openai"
    for name in ("openai", "gemini"):
        db_session.query(AIProviderConfig).filter_by(provider_name=name).first().encrypted_api_key = encrypt_secret(f"key-{name}-123456")
    db_session.commit()

    no_credits = Exception("litellm.RateLimitError: OpenAIException - You have no credits remaining. Add credits to continue.")
    busy = Exception("503 This model is currently experiencing high demand.")
    with patch("backend.ai.gateway.litellm.completion", side_effect=[no_credits, busy, busy, busy]) as call:
        res = chat_generate_or_propose_changes(db_session, "Thailand 5 nights", [])

    models = [c.kwargs["model"] for c in call.call_args_list]
    assert sum(1 for m in models if not m.startswith("gemini/")) == 1  # one OpenAI attempt only
    assert res["proposed_itinerary"] is None
    assert "**OpenAI:** the account has no credits left" in res["reply"]
    assert "**Google Gemini:** busy right now" in res["reply"]
    assert "Anthropic" not in res["reply"]  # providers without a key are not listed as problems
