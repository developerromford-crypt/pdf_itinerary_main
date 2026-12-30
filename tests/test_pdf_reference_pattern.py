"""The PDF follows the Romford reference brochure pattern (Adriatic Bays & Heritage / Bosnian Bridges)."""
import copy

import pytest

from backend.pdf import generator as g
from backend.services.itinerary_service import carry_forward_extras
from tests.fixtures_adriatic import ADRIATIC

fitz = pytest.importorskip("fitz")


def _pages(path):
    with fitz.open(str(path)) as doc:
        return [page.get_text() for page in doc]


def test_reference_brochure_sections_in_order():
    path = g.generate_itinerary_pdf(copy.deepcopy(ADRIATIC), "test_reference_pattern.pdf", "europe", online_photos=False)
    try:
        pages = _pages(path)
        assert len(pages) == 10  # same page count as the reference brochure
        cover, highlights, *rest = pages
        for text in ("EUROPEAN SELF-DRIVE COLLECTION", "EURO DRIVE", "ADRIATIC BAYS", "& HERITAGE", "4 NIGHTS / 5 DAYS",
                     "MONTENEGRO", "ALBANIA", "COUNTRIES", "4 N / 5 D", "PODGORICA", "ROUND TRIP",
                     "DESIGNED BY ROMFORD HOLIDAYS", "VIRPAZAR*"):
            assert text in cover, text
        assert "TWO COUNTRIES, CASTLES & ADRIATIC BAYS" in highlights and "TOUR HIGHLIGHTS" in highlights
        assert "SHKODER & ROZAFA CASTLE" in highlights
        for n, page in enumerate(rest[:5], start=1):
            for text in (f"DAY 0{n}", "ROUTE", "APPROX. DISTANCE", "DRIVING TIME", f"YOUR DAY {n} ACTIVITIES",
                         "OVERNIGHT", "MEALS", "EURO DRIVE / ADRIATIC BAYS & HERITAGE"):
                assert text in page, (n, text)
        assert "Coming next:" not in rest[0]  # the two bottom pictures are printed large, without captions
        assert "Departure - no overnight stay" in rest[4]
        assert "Travel note: Sveti Stefan is viewed from the mainland" in rest[2]
        glance, photos, package = rest[5:]
        assert "YOUR JOURNEY AT A GLANCE" in glance and "4 NIGHTS / 5 DAYS / 2 COUNTRIES" in glance
        assert all(h in glance for h in ("HOTELS & MEALS", "YOUR SELF-DRIVE JOURNEY", "OPTIONAL EXPERIENCES"))
        assert "BEST LOCATIONS FOR PHOTOGRAPHY" in photos and "PERAST & PODGORICA" in photos
        for text in ("PACKAGE INCLUSIONS & EXCLUSIONS", "PROPOSED INCLUSIONS", "Package basis for your quotation",
                     "EXCLUSIONS", "BOOKING TERMS", "SIM card", "Parking charges"):
            assert text in package, text
        # Footer contact on every interior page, page numbers from 02
        assert all("+91 90722 22451" in p for p in pages[1:]) and "02" in pages[1] and "10" in pages[9]
    finally:
        path.unlink(missing_ok=True)


def test_route_stepper_follows_the_route_in_order():
    br = g.build_brochure(ADRIATIC, "europe")
    # Shkoder, Budva, Kotor, then the second Podgorica, then Airport (not the final Airport on day 1)
    assert [d["reached"] for d in br["days"]] == [1, 3, 5, 9, 11]
    bosnia = {"title": "Bosnian Bridges", "destination_country": "Bosnia & Herzegovina", "active_version": {
        "brochure": {"route_stops": ["Sarajevo", "Konjic", "Mostar", "Blagaj", "Kravica", "Mostar", "Sarajevo"]},
        "days": [{"day_number": 1, "route_summary": "Sarajevo Airport - Sarajevo hotel"},
                 {"day_number": 2, "route_summary": "Sarajevo - Konjic - Mostar"},
                 {"day_number": 3, "route_summary": "Mostar - Blagaj - Kravica - Mostar"},
                 {"day_number": 4, "route_summary": "Mostar - Tunnel of Hope - Sarajevo"},
                 {"day_number": 5, "route_summary": "Sarajevo hotel - Sarajevo Airport"}]}}
    assert [d["reached"] for d in g.build_brochure(bosnia, "europe")["days"]] == [0, 2, 5, 6, 6]


def test_itinerary_without_brochure_wording_is_filled_in():
    old = {
        "title": "Thailand Pattaya & Bangkok", "destination_country": "Thailand", "destination_cities": "Pattaya, Bangkok",
        "num_days": 2, "num_nights": 1, "arrival_date": "2027-01-10",
        "active_version": {
            "overview": "A relaxed beach-and-city escape. Two days of shows and temples.",
            "transportations": [{"mode": "Private transfer", "details": "Airport transfers"}],
            "days": [
                {"day_number": 1, "title": "Pattaya", "destination_city": "Pattaya", "route_summary": "BKK -> Pattaya",
                 "activities": [{"title": "Alcazar Show", "description": "Evening cabaret. Allow two hours."}]},
                {"day_number": 2, "title": "Bangkok", "destination_city": "Bangkok", "route_summary": "Pattaya -> Bangkok",
                 "activities": [{"title": "Grand Palace", "description": "Royal palace."}]},
            ],
        },
    }
    br = g.build_brochure(old, "thailand_malaysia")
    assert br["series"] == "THAILAND" and br["trip_name"] == "PATTAYA & BANGKOK"  # no "THAILAND" twice on the cover
    assert br["tagline"] == "A relaxed beach-and-city escape" and br["cover_summary"] == "Two days of shows and temples."
    assert br["stats"][1] == ("1 N / 2 D", "JANUARY JOURNEY")
    assert br["days"][0]["route"] == "BKK - Pattaya"
    assert br["days"][0]["points"][0].startswith("**Alcazar Show**: Evening cabaret.")
    assert br["days"][1]["overnight"] == "Departure - no overnight stay"
    assert br["highlights"] and br["header"] == "THAILAND / PATTAYA & BANGKOK"


def test_editor_changes_reset_stale_brochure_bullets():
    class Prev:
        snapshot_json = {"days": [{"day_number": 1, "route_summary": "A - B", "activities": [{"title": "Old visit"}],
                                   "activity_points": ["Visit **Old place**."], "distance": "Approx. 10 km",
                                   "driving_time": "Allow 1 hr", "travel_note": "Park outside."}]}

    same = carry_forward_extras({"days": [{"day_number": 1, "route_summary": "A - B", "activities": [{"title": "Old visit"}]}]}, Prev())
    assert same["days"][0]["activity_points"] == ["Visit **Old place**."] and same["days"][0]["distance"] == "Approx. 10 km"
    changed = carry_forward_extras({"days": [{"day_number": 1, "route_summary": "A - C", "activities": [{"title": "New visit"}]}]}, Prev())
    day = changed["days"][0]
    assert "activity_points" not in day and "distance" not in day and "driving_time" not in day
    assert day["travel_note"] == "Park outside."


def test_glance_page_never_spills_onto_an_extra_page():
    trip = copy.deepcopy(ADRIATIC)
    long_text = "Switzerland belongs to the Schengen zone; standard European entry regulations apply. " * 6
    trip["active_version"]["brochure"]["glance_notes"] = [
        {"heading": h, "text": long_text} for h in ("Hotels & meals", "Your self-drive journey", "Optional experiences", "Good to know")]
    path = g.generate_itinerary_pdf(trip, "test_glance_fit.pdf", "europe", online_photos=False)
    try:
        pages = _pages(path)
        assert len(pages) == 10
        glance = pages[7]
        assert "YOUR JOURNEY AT A GLANCE" in glance and "HOTELS & MEALS" in glance and "Driving figures" in glance
        assert "BEST LOCATIONS FOR PHOTOGRAPHY" in pages[8]
    finally:
        path.unlink(missing_ok=True)
