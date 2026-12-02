"""Layout, contact number and photo matching rules for the branded PDF (offline)."""
import re

from backend.services.destinations import resolve_destination_mapping
from backend.pdf import generator as g


def _itinerary(country, cities, day_titles):
    return {
        "title": f"{country} test trip",
        "destination_country": country,
        "destination_cities": ", ".join(cities),
        "num_days": len(day_titles),
        "num_nights": len(day_titles) - 1,
        "customer": {"name": "Test", "adults": 2, "children": 0},
        "active_version": {
            "accommodations": [],
            "transportations": [],
            "inclusions": ["Hotel"],
            "exclusions": ["Flights"],
            "days": [
                {"day_number": i + 1, "title": t, "destination_city": cities[i % len(cities)], "activities": []}
                for i, t in enumerate(day_titles)
            ],
        },
    }


def test_europe_and_southeast_asia_get_their_own_layout_and_phone(db_session):
    assert resolve_destination_mapping(db_session, "Montenegro")["pdf_template"] == "europe"
    assert resolve_destination_mapping(db_session, "Albania")["pdf_template"] == "europe"
    assert resolve_destination_mapping(db_session, "Malaysia")["pdf_template"] == "thailand_malaysia"

    assert g.style_for_template("europe") == "europe"
    assert g.style_for_template("thailand_malaysia") == "thailand"
    assert g.CONTACTS["europe"]["phone"] == "+91 90722 22451"
    assert g.CONTACTS["thailand"]["phone"] == "+91 9037885204"


def test_both_layouts_render_offline():
    eu = g.generate_itinerary_pdf(_itinerary("Montenegro", ["Kotor", "Budva"], ["Kotor Old Town", "Budva Riviera"]),
                                  "test_style_eu.pdf", "europe", online_photos=False)
    th = g.generate_itinerary_pdf(_itinerary("Thailand", ["Phuket"], ["Arrival in Phuket", "Phi Phi Islands"]),
                                  "test_style_th.pdf", "thailand_malaysia", online_photos=False)
    try:
        for path in (eu, th):
            # cover + overview + 2 day pages + package page
            assert len(re.findall(rb"/Type\s*/Page(?!s)", path.read_bytes())) == 5
    finally:
        eu.unlink(missing_ok=True)
        th.unlink(missing_ok=True)


def test_library_photos_follow_itinerary_keywords_not_day_numbers():
    # Day 2 of this trip is the Marble Temple, so the Marble Temple photo goes on Day 2 (it is "day5" in the library).
    days = [
        {"day_number": 1, "title": "Arrival in Bangkok", "destination_city": "Bangkok", "activities": []},
        {"day_number": 2, "title": "Bangkok temples", "destination_city": "Bangkok",
         "activities": [{"title": "Marble Temple"}]},
    ]
    photos = g._collect_photos("Thailand", ["Bangkok"], days, online=False, title="Bangkok city break")
    assert photos["days"][2][0][0].name == "thailand_day5.png"
    assert photos["days"][1] == []  # nothing in the library is about this day
    # No "pattaya" anywhere in the trip, so the Pattaya cover is not used
    assert photos["cover"] is None
    assert any("Marble Temple" in credit for credit in photos["credits"])


def test_phuket_trip_does_not_reuse_pattaya_photos():
    days = [{"day_number": 1, "title": "Arrival in Phuket", "destination_city": "Phuket", "activities": []}]
    photos = g._collect_photos("Thailand", ["Phuket"], days, online=False, title="Phuket beaches")
    assert photos["cover"] is None and photos["hero"] is None
    assert photos["days"][1] == []


def test_ai_photo_hint_picks_the_landmark_photo():
    # Day text alone says nothing about a temple; the AI's photo_query does.
    days = [{"day_number": 1, "title": "Bangkok at leisure", "destination_city": "Bangkok", "activities": []}]
    hints = {"cover": None, "days": {1: "Marble Temple Bangkok"}}
    photos = g._collect_photos("Thailand", ["Bangkok"], days, online=False, title="Bangkok", hints=hints)
    assert photos["days"][1][0][0].name == "thailand_day5.png"
