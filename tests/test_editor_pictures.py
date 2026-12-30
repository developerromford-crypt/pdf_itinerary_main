"""Itinerary editor: the PDF's pictures can be seen and replaced, and earlier PDFs stay in the library."""
import copy

import pytest

from tests.test_image_database import picture, upload

fitz = pytest.importorskip("fitz")


def make_itinerary(client) -> dict:
    res = client.post("/api/itineraries/generate-from-form",
                      json={"destination_country": "Austria", "destination_cities": "Vienna, Salzburg", "num_days": 3, "num_nights": 2})
    assert res.status_code == 200, res.text
    return res.json()


def version_body(itinerary, **changes) -> dict:
    version = itinerary["active_version"]
    body = {key: copy.deepcopy(version[key]) for key in
            ("days", "inclusions", "exclusions", "important_info", "accommodations", "transportations")}
    body.update(changes)
    return body


def manual_pdf(client, itinerary_id):
    ids = [upload(client, place=name, data=picture(color)).json()["image"]["id"]
           for name, color in (("Vienna", (200, 30, 30)), ("Salzburg", (30, 200, 30)))]
    res = client.post(f"/api/itineraries/{itinerary_id}/pdf", json={"photo_mode": "manual", "image_ids": ids})
    assert res.status_code == 200, res.text
    return res.json()


def plan_of(client, itinerary_id) -> dict:
    return client.get(f"/api/itineraries/{itinerary_id}").json()["active_version"]["photo_plan"]


def test_replaced_picture_is_kept_and_printed_and_old_pdfs_remain(client):
    itinerary = make_itinerary(client)
    iid = itinerary["id"]
    first = manual_pdf(client, iid)
    plan = plan_of(client, iid)
    assert plan["cover"] and plan["day1.banner"]
    assert client.get(f"/api/pdf/photos/{plan['cover']['photo_id']}/thumb").status_code == 200

    new = client.post(f"/api/itineraries/{iid}/photos/upload",
                      files={"file": ("n.png", picture((20, 20, 220)), "image/png")}).json()["photo_id"]
    plan["cover"] = {"photo_id": new, "caption": "", "credit": ""}
    plan["day1.banner"] = None
    itinerary = client.get(f"/api/itineraries/{iid}").json()
    saved = client.post(f"/api/itineraries/{iid}/versions", json=version_body(itinerary, photo_plan=plan))
    assert saved.status_code == 200, saved.text

    second = client.post(f"/api/itineraries/{iid}/pdf", json={"photo_mode": "saved"}).json()
    after = plan_of(client, iid)
    assert after["cover"]["photo_id"] == new and after["day1.banner"] is None
    third = client.post(f"/api/itineraries/{iid}/pdf", json={"photo_mode": "saved"}).json()

    names = [p["filename"] for p in client.get(f"/api/itineraries/{iid}/pdfs").json()["items"]]
    assert names == [third["filename"], second["filename"], first["filename"]] and len(set(names)) == 3
    assert client.get("/api/pdf/latest").json()["pdf"]["filename"] == third["filename"]

    cover = fitz.open(stream=client.get(third["preview_url"]).content, filetype="pdf")[0]
    pix = cover.get_pixmap()
    red, _green, blue = pix.pixel(pix.width - 20, pix.height // 2)[:3]
    assert blue > red  # the replaced (blue) picture is on the cover, not the red one

    assert client.delete(f"/api/itineraries/{iid}").status_code == 200


def test_pictures_follow_their_day_when_days_are_moved(client):
    itinerary = make_itinerary(client)
    iid = itinerary["id"]
    manual_pdf(client, iid)
    itinerary = client.get(f"/api/itineraries/{iid}").json()
    before = itinerary["active_version"]["photo_plan"]

    body = version_body(itinerary)
    body["days"][0], body["days"][1] = body["days"][1], body["days"][0]
    for number, day in enumerate(body["days"], start=1):
        day["day_number"] = number
    # saved without a plan, as a chat edit would be
    after = client.post(f"/api/itineraries/{iid}/versions", json=body).json()["active_version"]["photo_plan"]
    assert after["day2.banner"] == before["day1.banner"] and after["day1.banner"] == before["day2.banner"]
    assert after["cover"] == before["cover"]


def test_empty_slots_are_filled_for_the_editor_without_replacing_chosen_ones(client):
    itinerary = make_itinerary(client)
    iid = itinerary["id"]
    manual_pdf(client, iid)
    plan = plan_of(client, iid)
    plan["day1.banner"] = None  # removed by staff: must stay removed
    cover = plan.pop("cover")
    itinerary = client.get(f"/api/itineraries/{iid}").json()
    client.post(f"/api/itineraries/{iid}/versions", json=version_body(itinerary, photo_plan=plan))

    res = client.post(f"/api/itineraries/{iid}/photos/auto")
    assert res.status_code == 200, res.text
    filled = res.json()["photo_plan"]
    assert filled["day1.banner"] is None and filled["hero"] == plan["hero"]
    assert filled.get("cover") is None or client.get(f"/api/pdf/photos/{filled['cover']['photo_id']}/thumb").status_code == 200
    assert plan_of(client, iid) == filled
    assert cover["photo_id"]


def test_pdf_pictures_are_filed_in_the_image_database_only_when_asked(client):
    itinerary = make_itinerary(client)
    iid = itinerary["id"]
    before = client.get("/api/images?limit=200").json()["total"]
    new = client.post(f"/api/itineraries/{iid}/photos/upload",
                      files={"file": ("n.png", picture((90, 10, 140)), "image/png")}).json()["photo_id"]
    plan = {"cover": {"photo_id": new, "caption": "Hallstatt Lakeside", "credit": ""}}
    client.post(f"/api/itineraries/{iid}/versions", json=version_body(itinerary, photo_plan=plan))
    assert client.post(f"/api/itineraries/{iid}/pdf", json={"photo_mode": "saved"}).status_code == 200
    url = f"/api/itineraries/{iid}/photos/save-to-database"
    assert client.get("/api/images?limit=200").json()["total"] == before  # making a PDF saves nothing by itself
    count = client.post(f"{url}?dry_run=true").json()["count"]
    assert count >= 1 and client.get("/api/images?limit=200").json()["total"] == before  # asking saves nothing
    assert client.post(url).json()["count"] == count
    found = client.get("/api/images?q=hallstatt lakeside").json()["items"]
    assert len(found) == 1 and found[0]["country"] == "Austria"
    total = client.get("/api/images?limit=200").json()["total"]
    assert total == before + count
    assert client.post(url).json()["count"] == 0
    assert client.get("/api/images?limit=200").json()["total"] == total


def test_picture_added_in_the_editor_is_filed_under_the_typed_name(client):
    iid = make_itinerary(client)["id"]
    new = client.post(f"/api/itineraries/{iid}/photos/upload",
                      files={"file": ("n.png", picture((5, 140, 140)), "image/png")}).json()["photo_id"]
    url = f"/api/itineraries/{iid}/photos/{new}/keep"
    first = client.post(url, json={"name": ""}).json()
    assert first == {"saved": True, "duplicate": False, "country": "Austria"}
    # typing the name later renames the same picture instead of adding it twice
    assert client.post(url, json={"name": "Gosau Mirror Lake"}).json()["duplicate"] is True
    assert len(client.get("/api/images?q=gosau mirror").json()["items"]) == 1
    assert client.post(f"/api/itineraries/{iid}/photos/999999/keep", json={}).status_code == 404
