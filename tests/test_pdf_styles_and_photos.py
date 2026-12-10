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
            # cover + tour highlights + 2 day pages + journey at a glance + package page
            assert len(re.findall(rb"/Type\s*/Page(?!s)", path.read_bytes())) == 6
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
    # Nothing in the library is about Day 1: it gets no photo rather than an unrelated one
    assert photos["days"][1] == []
    # No "pattaya" anywhere in the trip, so the Pattaya cover is never picked; the trip's own photo fills the cover
    assert photos["cover"].name == "thailand_day5.png"
    assert all("Pattaya" not in credit for credit in photos["credits"])
    assert any("Marble Temple" in credit for credit in photos["credits"])


def test_day_without_a_photo_of_its_own_place_is_left_without_one(monkeypatch):
    """Only pictures of the day's own place are used: Granada found nothing, so it is not padded with Seville photos."""
    from backend.pdf.images import Photo

    def fake_find(requests, want_per_query=1, want=None):
        found = {}
        for query, _subject, _place in requests:
            if query == "Seville Spain":
                found[query] = [Photo(path=str(g.PHOTO_DIR / f"thailand_day{i}.png"), title=f"Seville {i}",
                                      artist="", licence="CC BY 4.0", query=query) for i in (1, 2, 3)]
            else:
                found[query] = []
        return found

    monkeypatch.setattr(g.photo_lookup, "find_photos", fake_find)
    monkeypatch.setattr(g, "_load_library", lambda: [])
    days = [
        {"day_number": 1, "title": "Arrive Seville", "destination_city": "Seville", "activities": [{"title": "Unknownplace Walk"}]},
        {"day_number": 2, "title": "Granada", "destination_city": "Granada", "activities": [{"title": "Nothingfound Palace"}]},
    ]
    photos = g._collect_photos("Spain", ["Seville", "Granada"], days, online=True, title="Andalusia")
    assert photos["cover"] is not None and photos["hero"] is not None
    assert photos["days"][1] and photos["days"][2] == []


def test_animals_objects_and_interiors_are_not_used_as_place_photos():
    from backend.pdf.images import _CAMERA_NAME, _UNWANTED_FILE

    assert _CAMERA_NAME.search("At Geneva 2024 355.jpg") and _CAMERA_NAME.search("At_Geneva_2024_355.jpg".replace("_", " ")) and _CAMERA_NAME.search("Geneve 2024 (96).jpg") and _CAMERA_NAME.search("IMG_1234.jpg")
    assert not _CAMERA_NAME.search("Chapel Bridge, Lucerne.jpg") and not _CAMERA_NAME.search("Chapel Bridge, Lucerne, Switzerland 4 July 2026")

    for title in ("Black-headed gull in flight at Lake Geneva", "Barn near Wilderswil - Lauterbrunnen", "Cows near Zermatt",
                  "Hotel room interior Kotor", "Portrait of a man in Budva", "Food dish in Shkoder", "Swiss Airbus A350 at Geneva Airport", "Airliner on the apron, Geneva"):
        assert _UNWANTED_FILE.search(title), title
    for title in ("Chapel Bridge, Lucerne", "Rozafa Castle, Shkoder", "Matterhorn from Gornergrat", "Bay of Kotor panorama"):
        assert not _UNWANTED_FILE.search(title), title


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


def test_day_uses_a_spare_photo_of_a_place_on_its_own_route(monkeypatch):
    from backend.pdf.images import Photo

    def fake_find(requests, want_per_query=1, want=None):
        return {q: ([Photo(path=str(g.PHOTO_DIR / f"thailand_day{i}.png"), title=f"Lauterbrunnen valley {i}",
                           artist="", licence="CC0", query=q) for i in (1, 2, 3, 4)] if q == "Lauterbrunnen Switzerland" else [])
                for q, _s, _p in requests}

    monkeypatch.setattr(g.photo_lookup, "find_photos", fake_find)
    monkeypatch.setattr(g, "_load_library", lambda: [])
    days = [
        {"day_number": 1, "title": "Lauterbrunnen", "destination_city": "Lauterbrunnen", "activities": []},
        {"day_number": 2, "title": "Grindelwald", "destination_city": "Interlaken",
         "route_summary": "Interlaken - Lauterbrunnen - Grindelwald", "activities": [{"title": "Nothingfound Glacier"}]},
        {"day_number": 3, "title": "Geneva", "destination_city": "Geneva", "route_summary": "Zermatt - Geneva", "activities": []},
    ]
    photos = g._collect_photos("Switzerland", ["Lauterbrunnen", "Interlaken", "Geneva"], days, online=True, title="Swiss")
    assert photos["days"][2] and "lauterbrunnen" in photos["days"][2][0][1].lower()  # on day 2's route
    assert photos["days"][3] == []  # Geneva and Zermatt: no photo of them, so none of Lauterbrunnen either


def test_day_banner_reuses_its_own_place_photo_rather_than_staying_blank(monkeypatch):
    from backend.pdf.images import Photo

    def fake_find(requests, want_per_query=1, want=None):
        return {q: ([Photo(path=str(g.PHOTO_DIR / f"thailand_day{i}.png"), title=f"Geneva view {i}",
                           artist="", licence="CC0", query=q) for i in (1, 2)] if q.startswith("Geneva") else [])
                for q, _s, _p in requests}

    monkeypatch.setattr(g.photo_lookup, "find_photos", fake_find)
    monkeypatch.setattr(g, "_load_library", lambda: [])
    days = [
        {"day_number": 1, "title": "Geneva", "destination_city": "Geneva", "activities": []},
        {"day_number": 2, "title": "Geneva Old Town", "destination_city": "Geneva", "activities": [{"title": "Nothingfound Walk"}]},
        {"day_number": 3, "title": "Zermatt", "destination_city": "Zermatt", "activities": []},
    ]
    photos = g._collect_photos("Switzerland", ["Geneva"], days, online=True, title="Swiss")
    banners = [photos["days"][n][0][0] if photos["days"][n] else None for n in (1, 2, 3)]
    assert banners[0] and banners[1] and banners[0] != banners[1]  # both Geneva days have a Geneva banner
    assert "geneva" in photos["days"][2][0][1].lower()
    assert banners[2] is None  # no Zermatt photo found: a plain banner, never a Geneva one
