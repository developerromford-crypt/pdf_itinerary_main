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
    assert "could not be reached" in res["reply"]
