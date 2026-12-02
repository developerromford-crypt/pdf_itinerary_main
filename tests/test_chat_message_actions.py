"""Edit / delete / regenerate / rename / delete-chat endpoints (AI stubbed, no network)."""

CALLS = []


def _fake_chat(**kwargs):
    CALLS.append({"message": kwargs["user_message"], "history": [m["content"] for m in kwargs["chat_history"]]})
    n = len(CALLS)
    return {"reply": f"reply {n} to: {kwargs['user_message']}", "proposed_itinerary": {"title": f"Draft {n}"}, "ai_meta": {}}


def _setup(client, monkeypatch):
    CALLS.clear()
    monkeypatch.setattr("backend.routers.chat.chat_generate_or_propose_changes", _fake_chat)
    thread_id = client.post("/api/chat/threads", json={"title": "Test chat"}).json()["id"]
    client.post(f"/api/chat/threads/{thread_id}/messages", json={"message": "Thailand 5 days"})
    client.post(f"/api/chat/threads/{thread_id}/messages", json={"message": "Add Phuket"})
    return thread_id


def _messages(client, thread_id):
    return client.get(f"/api/chat/threads/{thread_id}").json()["messages"]


def test_edit_user_message_drops_later_messages_and_reanswers(client, monkeypatch):
    thread_id = _setup(client, monkeypatch)
    first_user = _messages(client, thread_id)[0]

    resp = client.put(f"/api/chat/threads/{thread_id}/messages/{first_user['id']}", json={"message": "Malaysia 4 days"})
    assert resp.status_code == 200, resp.text

    msgs = _messages(client, thread_id)
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[0]["content"] == "Malaysia 4 days"
    assert "Malaysia 4 days" in msgs[1]["content"]
    assert CALLS[-1]["history"] == []  # nothing before the edited message is sent as history


def test_only_user_messages_can_be_edited(client, monkeypatch):
    thread_id = _setup(client, monkeypatch)
    assistant = _messages(client, thread_id)[1]
    resp = client.put(f"/api/chat/threads/{thread_id}/messages/{assistant['id']}", json={"message": "hack"})
    assert resp.status_code == 400


def test_delete_latest_draft_brings_back_previous_draft(client, monkeypatch):
    thread_id = _setup(client, monkeypatch)
    msgs = _messages(client, thread_id)
    assert [m["proposal_status"] for m in msgs if m["role"] == "assistant"] == ["superseded", "pending"]
    assert client.get(f"/api/chat/threads/{thread_id}").json()["pending_proposal"] == {"title": "Draft 2"}

    resp = client.delete(f"/api/chat/threads/{thread_id}/messages/{msgs[-1]['id']}")
    assert resp.status_code == 200
    data = client.get(f"/api/chat/threads/{thread_id}").json()
    assert len(data["messages"]) == 3
    assert data["pending_proposal"] == {"title": "Draft 1"}

    # Deleting the only remaining draft leaves no open draft
    client.delete(f"/api/chat/threads/{thread_id}/messages/{data['messages'][1]['id']}")
    assert client.get(f"/api/chat/threads/{thread_id}").json()["pending_proposal"] is None


def test_follow_up_sees_current_draft_and_questions_keep_it(client, monkeypatch):
    seen = []

    def fake(**kwargs):
        seen.append(kwargs["existing_itinerary"])
        if "visa" in kwargs["user_message"]:
            return {"reply": "Visa on arrival for 30 days.", "proposed_itinerary": None, "ai_meta": {}}
        return {"reply": "Here is the plan", "proposed_itinerary": {"title": f"Draft {len(seen)}"}, "ai_meta": {}}

    monkeypatch.setattr("backend.routers.chat.chat_generate_or_propose_changes", fake)
    thread_id = client.post("/api/chat/threads", json={"title": "Thailand"}).json()["id"]
    client.post(f"/api/chat/threads/{thread_id}/messages", json={"message": "Thailand 5 nights"})
    client.post(f"/api/chat/threads/{thread_id}/messages", json={"message": "Do they need a visa?"})
    client.post(f"/api/chat/threads/{thread_id}/messages", json={"message": "Add Phuket"})

    assert seen[0] is None  # first message: no draft yet
    assert seen[1] == {"title": "Draft 1"}  # the follow-up works on the current draft
    assert seen[2] == {"title": "Draft 1"}  # a plain question did not throw the draft away
    assert client.get(f"/api/chat/threads/{thread_id}").json()["pending_proposal"] == {"title": "Draft 3"}


def test_regenerate_replaces_last_reply(client, monkeypatch):
    thread_id = _setup(client, monkeypatch)
    resp = client.post(f"/api/chat/threads/{thread_id}/regenerate")
    assert resp.status_code == 200, resp.text
    msgs = _messages(client, thread_id)
    assert len(msgs) == 4
    assert msgs[-1]["content"] == "reply 3 to: Add Phuket"
    assert CALLS[-1]["history"] == ["Thailand 5 days", "reply 1 to: Thailand 5 days"]


def test_rename_and_delete_thread(client, monkeypatch):
    thread_id = _setup(client, monkeypatch)
    assert client.patch(f"/api/chat/threads/{thread_id}", json={"title": "Smith family"}).json()["title"] == "Smith family"
    assert client.patch(f"/api/chat/threads/{thread_id}", json={"title": "  "}).status_code == 400

    assert client.delete(f"/api/chat/threads/{thread_id}").status_code == 200
    assert client.get(f"/api/chat/threads/{thread_id}").status_code == 404
