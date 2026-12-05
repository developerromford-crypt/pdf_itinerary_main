"""Library region folders: itineraries are filed by destination automatically."""
from backend.models import Itinerary
from backend.services.destinations import resolve_destination_mapping


def region(db, country, cities=None):
    return resolve_destination_mapping(db, country, cities)["region_name"]


def test_countries_and_cities_go_to_the_right_folder(db_session):
    assert region(db_session, "Switzerland") == "EUROPE"
    assert region(db_session, "Turkey") == "EUROPE"
    assert region(db_session, "Bali") == "FAR EAST"
    assert region(db_session, "Japan") == "FAR EAST"
    assert region(db_session, "Dubai") == "ASIA"
    assert region(db_session, "United Arab Emirates") == "ASIA"
    assert region(db_session, "Georgia & Armenia") == "CENTRAL ASIA"
    assert region(db_session, "Mauritius") == "AFRICA"
    assert region(db_session, "Australia") == "OTHER"
    # A country we do not list, but a city we do
    assert region(db_session, "Somewhere", "Zurich, Lucerne") == "EUROPE"


def test_whole_word_matching_and_first_country_named(db_session):
    # "oman" must not match inside "romania"
    assert region(db_session, "Romania & Bulgaria") == "EUROPE"
    # Multi-country trip: the first country named decides the folder
    assert region(db_session, "Thailand, Malaysia, Singapore") == "FAR EAST"
    assert resolve_destination_mapping(db_session, "Thailand & Malaysia")["pdf_template"] == "thailand_malaysia"


def _add(db, title, country, region_name="OTHER", cities=None):
    db.add(Itinerary(title=title, destination_country=country, destination_cities=cities, region=region_name, num_days=5))
    db.commit()


def test_folders_endpoint_counts_and_refiles_unfiled_itineraries(client, db_session):
    _add(db_session, "Alps", "Switzerland", "EUROPE")
    _add(db_session, "Paris trip", "France", "EUROPE")
    _add(db_session, "Bali escape", "Bali")  # saved before Bali was known: still in OTHER
    _add(db_session, "Sydney", "Australia")

    resp = client.get("/api/itineraries/folders")
    assert resp.status_code == 200
    folders = {f["region"]: f for f in resp.json()["folders"]}
    assert list(folders) == ["AFRICA", "ASIA", "CENTRAL ASIA", "EUROPE", "FAR EAST", "OTHER"]
    assert folders["EUROPE"]["count"] == 2
    assert folders["FAR EAST"]["count"] == 1  # Bali moved out of OTHER
    assert folders["OTHER"]["count"] == 1
    assert folders["AFRICA"]["count"] == 0 and folders["AFRICA"]["updated_at"] is None
    assert folders["EUROPE"]["updated_at"]

    europe = client.get("/api/itineraries", params={"region": "EUROPE"}).json()["items"]
    assert {i["title"] for i in europe} == {"Alps", "Paris trip"}


def test_changing_destination_moves_itinerary_to_new_folder(client, monkeypatch):
    from tests.test_library_delete_and_rich_pdf import RICH, _chat_to_itinerary

    _thread, itin = _chat_to_itinerary(client, monkeypatch, RICH)
    assert itin["region"] == "FAR EAST"  # Thailand

    version = itin["active_version"]
    days = [{k: v for k, v in d.items() if k not in ("highlights", "tip", "id")} for d in version["days"]]
    for d in days:
        d["activities"] = [{k: v for k, v in a.items() if k != "id"} for a in d["activities"]]
    saved = client.post(f"/api/itineraries/{itin['id']}/versions", json={
        "days": days, "destination_country": "Kenya", "change_summary": "Changed to safari",
    })
    assert saved.status_code == 200, saved.text
    assert saved.json()["region"] == "AFRICA"
