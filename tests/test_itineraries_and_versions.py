def test_form_generation_versioning_and_search(client):
    resp = client.post(
        "/api/itineraries/generate-from-form",
        json={
            "customer_name": "Alice Walker",
            "contact_number": "+447700900123",
            "adults": 2,
            "children": 1,
            "children_ages": "8",
            "destination_country": "Switzerland",
            "destination_cities": "Zurich, Lucerne, Interlaken",
            "arrival_date": "2027-06-15",
            "num_days": 5,
            "num_nights": 4,
            "transportation_modes": ["self-drive"],
            "hotel_category": "4-star",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    itin_id = data["id"]
    assert data["region"] == "EUROPE"
    assert data["current_version_number"] == 1
    assert len(data["active_version"]["days"]) == 5

    # Manual edit creates v2 while preserving v1
    v2_payload = {
        "change_summary": "Updated Day 2 hotel to 5-star",
        "title": data["title"],
        "destination_country": "Switzerland",
        "num_days": 5,
        "num_nights": 4,
        "inclusions": data["active_version"]["inclusions"],
        "exclusions": data["active_version"]["exclusions"],
        "days": data["active_version"]["days"],
        "accommodations": data["active_version"]["accommodations"],
        "transportations": data["active_version"]["transportations"],
    }
    v2_resp = client.post(f"/api/itineraries/{itin_id}/versions", json=v2_payload)
    assert v2_resp.status_code == 200
    assert v2_resp.json()["current_version_number"] == 2
    assert len(v2_resp.json()["versions_summary"]) == 2

    # Historical v1 still accessible
    v1_resp = client.get(f"/api/itineraries/{itin_id}?version=1")
    assert v1_resp.status_code == 200
    assert v1_resp.json()["active_version"]["version_number"] == 1

    # Library search by country; customer names are not part of the library
    search_resp = client.get("/api/itineraries?country=Switzerland")
    assert search_resp.status_code == 200
    assert search_resp.json()["count"] == 1
    assert "customer_name" not in search_resp.json()["items"][0]


def test_chatbot_propose_accept_and_shared_itinerary(client, monkeypatch):
    from backend.ai.itinerary_ai import _offline_fallback_template

    draft = _offline_fallback_template("Switzerland", "Paris, Zurich", 5, 4)
    monkeypatch.setattr(
        "backend.routers.chat.chat_generate_or_propose_changes",
        lambda **_: {"reply": "Draft ready", "proposed_itinerary": draft, "ai_meta": {}},
    )
    t_resp = client.post("/api/chat/threads", json={"title": "Europe Self-Drive Enquiry"})
    assert t_resp.status_code == 200
    thread_id = t_resp.json()["id"]

    m_resp = client.post(
        f"/api/chat/threads/{thread_id}/messages",
        json={"message": "Customer wants a 5-day Europe self-drive trip covering Paris and Zurich."},
    )
    assert m_resp.status_code == 200
    assert m_resp.json()["pending_proposal"] is not None

    acc_resp = client.post(f"/api/chat/threads/{thread_id}/accept-proposal")
    assert acc_resp.status_code == 200
    itin = acc_resp.json()["itinerary"]
    assert itin["id"] is not None
    assert itin["current_version_number"] == 1

    # Partial single-day regeneration creates v2
    regen_resp = client.post(
        f"/api/itineraries/{itin['id']}/regenerate-day",
        json={"day_number": 3, "instructions": "Add Rhine Falls visit"},
    )
    assert regen_resp.status_code == 200
    assert regen_resp.json()["current_version_number"] == 2
