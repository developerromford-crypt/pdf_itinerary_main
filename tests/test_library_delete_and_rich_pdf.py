"""Library delete, rich chat details reaching the PDF, and local-only AI gateways skipped on the hosted app."""
import copy
import re
from types import SimpleNamespace
from unittest.mock import patch

from backend.ai import gateway as gw_module
from backend.ai.gateway import AIGateway, encrypt_secret, seed_ai_providers
from backend.config import PDF_STORAGE_DIR
from backend.models import AIProviderConfig, ChatThread, GeneratedPDF
from tests.test_chat_to_pdf_flow import PROPOSAL

RICH = copy.deepcopy(PROPOSAL)
RICH.update({
    "overview": "A relaxed beach-and-city escape from Pattaya to Bangkok.",
    "trip_highlights": ["Sunset at Pattaya Viewpoint", "Grand Palace in Bangkok"],
    "good_to_know": ["Thailand gives most visitors visa-free entry", "January is dry and sunny"],
    "suggestions": ["Add a Chao Phraya dinner cruise"],
})
for day in RICH["days"]:
    day["highlights"] = [f"Highlight A of day {day['day_number']}", "Highlight B"]
    day["tip"] = f"Tip for day {day['day_number']}"


def _chat_to_itinerary(client, monkeypatch, proposal):
    monkeypatch.setattr(
        "backend.routers.chat.chat_generate_or_propose_changes",
        lambda **_k: {"reply": "Here is your draft.", "proposed_itinerary": proposal, "ai_meta": {}},
    )
    thread_id = client.post("/api/chat/threads", json={"title": "Enquiry"}).json()["id"]
    assert client.post(f"/api/chat/threads/{thread_id}/messages", json={"message": "Plan it"}).status_code == 200
    accepted = client.post(f"/api/chat/threads/{thread_id}/accept-proposal").json()
    return thread_id, accepted["itinerary"]


def test_rich_details_are_saved_and_survive_an_editor_save(client, monkeypatch):
    _thread_id, itin = _chat_to_itinerary(client, monkeypatch, RICH)
    version = itin["active_version"]
    assert version["overview"].startswith("A relaxed")
    assert version["trip_highlights"] == RICH["trip_highlights"]
    assert version["good_to_know"] and version["suggestions"]
    assert version["days"][0]["highlights"][0] == "Highlight A of day 1"
    assert version["days"][0]["tip"] == "Tip for day 1"

    # The editor sends days without highlights/tips; the new version keeps them.
    days = [{k: v for k, v in d.items() if k not in ("highlights", "tip", "id")} for d in version["days"]]
    for d in days:
        d["activities"] = [{k: v for k, v in a.items() if k != "id"} for a in d["activities"]]
    saved = client.post(f"/api/itineraries/{itin['id']}/versions", json={
        "days": days, "inclusions": version["inclusions"], "exclusions": version["exclusions"],
        "change_summary": "Manual edit",
    })
    assert saved.status_code == 200, saved.text
    v2 = saved.json()["active_version"]
    assert v2["version_number"] == 2
    assert v2["overview"] == version["overview"]
    assert v2["days"][1]["tip"] == "Tip for day 2"


def test_pdf_prints_chat_details(client, monkeypatch):
    _thread_id, itin = _chat_to_itinerary(client, monkeypatch, RICH)
    res = client.post(f"/api/itineraries/{itin['id']}/pdf", json={})
    assert res.status_code == 200, res.text
    path = PDF_STORAGE_DIR / res.json()["filename"]
    try:
        try:
            import fitz
        except ImportError:
            assert path.stat().st_size > 10_000
            return
        with fitz.open(path) as doc:
            text = " ".join(page.get_text() for page in doc)
        for expected in ("A relaxed beach-and-city escape", "GRAND PALACE IN BANGKOK", "YOUR DAY 3 ACTIVITIES",
                         "Highlight A of day 3", "Travel note: Tip for day 4", "GOOD TO KNOW",
                         "January is dry and sunny", "Chao Phraya dinner cruise"):
            assert expected in text, expected
        assert "STAFF ONLY" not in text
    finally:
        path.unlink(missing_ok=True)


def test_delete_itinerary_removes_it_but_keeps_the_chat(client, monkeypatch, db_session):
    thread_id, itin = _chat_to_itinerary(client, monkeypatch, RICH)
    pdf = client.post(f"/api/itineraries/{itin['id']}/pdf", json={}).json()

    res = client.delete(f"/api/itineraries/{itin['id']}")
    assert res.status_code == 200, res.text
    assert client.get(f"/api/itineraries/{itin['id']}").status_code == 404
    assert all(r["id"] != itin["id"] for r in client.get("/api/itineraries").json()["items"])
    assert not (PDF_STORAGE_DIR / pdf["filename"]).exists()
    assert db_session.query(GeneratedPDF).filter_by(filename=pdf["filename"]).count() == 0

    # The chat is still there, unlinked, with its plan back as the open draft: a new PDF can be made from it.
    thread = client.get(f"/api/chat/threads/{thread_id}").json()
    assert thread["itinerary_id"] is None
    assert thread["pending_proposal"]["title"] == RICH["title"]
    assert len(thread["messages"]) == 2
    again = client.post(f"/api/chat/threads/{thread_id}/accept-proposal")
    assert again.status_code == 200, again.text

    assert client.delete("/api/itineraries/99999").status_code == 404


def test_hosted_app_skips_gateways_on_a_local_computer(db_session, monkeypatch):
    seed_ai_providers(db_session)
    omni = db_session.query(AIProviderConfig).filter_by(provider_name="omniroute").first()
    db_session.query(AIProviderConfig).update({AIProviderConfig.is_default: False})
    omni.is_default = True
    omni.api_base_url = "http://localhost:20128/v1"
    omni.encrypted_api_key = encrypt_secret("omni-key-123")
    openai = db_session.query(AIProviderConfig).filter_by(provider_name="openai").first()
    openai.encrypted_api_key = encrypt_secret("sk-test-openai-1234")
    db_session.commit()

    ok = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="hi"))],
                         usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1, total_tokens=2))
    monkeypatch.setattr(gw_module, "RUNNING_ON_VERCEL", True)
    with patch("backend.ai.gateway.litellm.completion", return_value=ok) as call:
        res = AIGateway(db_session).complete(messages=[{"role": "user", "content": "Hi"}], operation="test")
    assert res["provider"] == "openai"  # OmniRoute on localhost was not even tried
    assert call.call_count == 1
    assert not re.search("localhost", str(call.call_args))
