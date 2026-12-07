"""Regression: chatbot message -> proposal -> accept -> branded PDF (no live AI call)."""
import re
from pathlib import Path

from backend.config import PDF_STORAGE_DIR


PROPOSAL = {
    "title": "Thailand 4-Day Pattaya & Bangkok",
    "destination_country": "Thailand",
    "destination_cities": "Pattaya, Bangkok",
    "num_days": 4,
    "num_nights": 3,
    "arrival_date": "2027-01-12",
    "adults": 2,
    "children": 1,
    "inclusions": ["3 hotel nights with breakfast"],
    "exclusions": ["Tiger Park entry"],
    "important_info": "Hotel options are subject to availability.",
    "internal_notes": "STAFF ONLY - must never appear in the PDF",
    "accommodations": [
        {"hotel_category": "3-star", "hotel_name": "Mike Garden Resort Hotel", "location": "Pattaya", "nights": 3},
    ],
    "transportations": [{"mode": "Private transfer", "details": "DMK airport - Pattaya", "pickup_day": 1, "dropoff_day": 4}],
    "days": [
        {
            "day_number": day,
            "title": f"Day {day} plan",
            "route_summary": "Pattaya -> Bangkok",
            "driving_hours": 1.5,
            "summary": f"Summary for day {day}.",
            "hotel_name": "Mike Garden Resort Hotel",
            "meals": "Breakfast",
            "internal_notes": "STAFF ONLY day note",
            "activities": [{"sort_order": 1, "title": "Alcazar Show", "description": "Evening show", "time_of_day": "Evening"}],
        }
        for day in range(1, 5)
    ],
}


def _fake_chat(**_kwargs):
    return {"reply": "Here is your Thailand draft.", "proposed_itinerary": PROPOSAL, "ai_meta": {}}


def test_chat_message_accept_and_generate_branded_pdf(client, monkeypatch):
    monkeypatch.setattr("backend.routers.chat.chat_generate_or_propose_changes", _fake_chat)

    thread = client.post("/api/chat/threads", json={"title": "New Enquiry Chat"}).json()
    thread_id = thread["id"]

    sent = client.post(f"/api/chat/threads/{thread_id}/messages", json={"message": "Thailand 4 days Pattaya and Bangkok"})
    assert sent.status_code == 200, sent.text
    assert sent.json()["pending_proposal"]["title"] == PROPOSAL["title"]

    accepted = client.post(f"/api/chat/threads/{thread_id}/accept-proposal")
    assert accepted.status_code == 200, accepted.text
    itinerary_id = accepted.json()["itinerary"]["id"]

    pdf = client.post(f"/api/itineraries/{itinerary_id}/pdf", json={})
    assert pdf.status_code == 200, pdf.text
    filename = pdf.json()["filename"]
    assert filename == "Thailand_4Days_Jan2027_v1.pdf"  # start date from the chat reaches the itinerary
    assert accepted.json()["itinerary"]["customer"]["children"] == 1
    path: Path = PDF_STORAGE_DIR / filename
    assert path.exists()

    raw = path.read_bytes()
    try:
        _check_pdf(path, raw)
    finally:
        path.unlink(missing_ok=True)  # keep the real storage/pdfs folder clean


def _check_pdf(path: Path, raw: bytes) -> None:
    # cover + tour highlights + 4 day pages + journey at a glance + package page ("/Type /Page", not "/Pages")
    assert len(re.findall(rb"/Type\s*/Page(?!s)", raw)) == 8

    try:
        import fitz  # PyMuPDF is optional; text checks run only when it is installed
    except ImportError:
        return

    doc = fitz.open(str(path))
    try:
        text = "\n".join(page.get_text() for page in doc)
    finally:
        doc.close()

    assert "TOUR HIGHLIGHTS" in text and "YOUR JOURNEY AT A GLANCE" in text
    assert "DAY 01" in text and "DAY 04" in text
    assert "Mike Garden Resort Hotel" in text
    assert "PACKAGE INCLUSIONS & EXCLUSIONS" in text
    # Internal staff notes must never reach the customer PDF
    assert "STAFF ONLY" not in text
