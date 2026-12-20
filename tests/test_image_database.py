"""Image Database: region folders with every country, uploads, pasted Google/image links, and manual PDF photos.

No test touches the internet: downloads are replaced by a stub."""
import copy
import io
from pathlib import Path

import pytest
from PIL import Image

from backend.config import PDF_STORAGE_DIR
from backend.pdf import generator as g
from backend.services import image_library as lib
from tests.fixtures_adriatic import ADRIATIC

fitz = pytest.importorskip("fitz")


def picture(color=(200, 60, 40), size=(1200, 800), fmt="PNG") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, format=fmt)
    return out.getvalue()


def upload(client, country="Austria", place="Hallstatt", data=None, name="a.png"):
    return client.post("/api/images/upload", data={"country": country, "place": place},
                       files={"file": (name, data or picture(), "image/png")})


# --- folders and countries ------------------------------------------------------------------------------------------

def test_every_region_folder_lists_all_its_countries(client):
    folders = {f["region"]: f for f in client.get("/api/images/folders").json()["folders"]}
    assert list(folders) == ["AFRICA", "ASIA", "CENTRAL ASIA", "EUROPE", "FAR EAST", "OTHER"]
    names = {r: {c["country"] for c in f["countries"]} for r, f in folders.items()}
    assert {"Austria", "Germany", "Switzerland", "France", "Italy", "Turkey", "Montenegro", "Albania"} <= names["EUROPE"]
    assert len(names["EUROPE"]) >= 45 and len(names["AFRICA"]) >= 50
    assert {"Kenya", "Egypt", "Morocco"} <= names["AFRICA"] and {"India", "Maldives"} <= names["ASIA"]
    assert {"Thailand", "Japan"} <= names["FAR EAST"] and {"Georgia", "Uzbekistan"} <= names["CENTRAL ASIA"]
    assert "Australia" in names["OTHER"]
    # a country sits in exactly one folder
    every = [c for n in names.values() for c in n]
    assert len(every) == len(set(every))
    assert all(c["count"] == 0 for c in folders["EUROPE"]["countries"])


def test_country_spellings_and_destination_matching(client):
    assert lib.canonical_country("czechia") == ("EUROPE", "Czech Republic")
    assert lib.canonical_country("  UAE ") == ("ASIA", "United Arab Emirates")
    assert lib.canonical_country("Atlantis") is None
    found = client.get("/api/images/match", params={"text": "Austria & Germany road trip"}).json()["countries"]
    assert [c["country"] for c in found] == ["Austria", "Germany"]
    # whole words only: "Oman" is not inside "Romania"
    assert [c["country"] for c in client.get("/api/images/match", params={"text": "Romania"}).json()["countries"]] == ["Romania"]


# --- uploads --------------------------------------------------------------------------------------------------------

def test_upload_is_filed_under_its_country_and_served_back(client):
    res = upload(client)
    assert res.status_code == 200, res.text
    image = res.json()["image"]
    assert (image["region"], image["country"], image["place"]) == ("EUROPE", "Austria", "Hallstatt")
    assert not res.json()["duplicate"] and not res.json()["low_resolution"]

    full = client.get(image["file_url"])
    thumb = client.get(image["thumb_url"])
    assert full.headers["content-type"] == "image/jpeg" and thumb.headers["content-type"] == "image/jpeg"
    assert len(thumb.content) < len(full.content) and Image.open(io.BytesIO(thumb.content)).width <= 400

    folders = {f["region"]: f for f in client.get("/api/images/folders").json()["folders"]}
    assert folders["EUROPE"]["count"] == 1
    assert {c["country"]: c["count"] for c in folders["EUROPE"]["countries"]}["Austria"] == 1
    listed = client.get("/api/images", params={"country": "Austria"}).json()
    assert listed["total"] == 1 and listed["items"][0]["id"] == image["id"]
    assert client.get("/api/images", params={"country": "Germany"}).json()["total"] == 0
    assert client.get("/api/images", params={"region": "europe", "q": "hallst"}).json()["total"] == 1


def test_big_and_transparent_pictures_are_normalised(client):
    big = upload(client, data=picture(size=(4000, 3000))).json()["image"]
    assert max(big["width"], big["height"]) == 1600
    out = io.BytesIO()
    Image.new("RGBA", (500, 400), (0, 0, 0, 0)).save(out, format="PNG")
    clear = upload(client, "Germany", "Berlin", out.getvalue()).json()["image"]
    first_pixel = Image.open(io.BytesIO(client.get(clear["file_url"]).content)).getpixel((5, 5))
    assert min(first_pixel) > 240  # transparent areas become white, not black


def test_duplicates_and_bad_files_are_refused_clearly(client):
    assert upload(client).status_code == 200
    again = upload(client).json()
    assert again["duplicate"] is True
    assert client.get("/api/images", params={"country": "Austria"}).json()["total"] == 1

    assert upload(client, country="Atlantis").status_code == 400
    bad = upload(client, data=b"this is not a picture")
    assert bad.status_code == 400 and "not a picture" in bad.json()["detail"]
    tiny = upload(client, data=picture(size=(40, 40)))
    assert tiny.status_code == 400 and "too small" in tiny.json()["detail"]
    small = upload(client, "Italy", "Rome", picture(size=(300, 200))).json()
    assert small["low_resolution"] is True


def test_rename_move_and_delete(client):
    image = upload(client).json()["image"]
    moved = client.patch(f"/api/images/{image['id']}", json={"place": "Salzburg", "country": "Germany"}).json()["image"]
    assert (moved["place"], moved["country"], moved["region"]) == ("Salzburg", "Germany", "EUROPE")
    assert client.delete(f"/api/images/{image['id']}").status_code == 200
    assert client.get(image["thumb_url"]).status_code == 404
    assert client.delete(f"/api/images/{image['id']}").status_code == 404


# --- pasted links ---------------------------------------------------------------------------------------------------

def test_google_links_are_unwrapped():
    n = lib.normalise_link
    assert n("https://www.google.com/imgres?imgurl=https%3A%2F%2Fexample.com%2Fa%2Fhallstatt.jpg&tbnid=x&docid=y") == "https://example.com/a/hallstatt.jpg"
    assert n("https://www.google.com/url?sa=i&url=https%3A%2F%2Fexample.com%2Fp.jpg&psig=1") == "https://example.com/p.jpg"
    assert n("https://drive.google.com/file/d/1AbC_dEf-9/view?usp=sharing") == "https://drive.google.com/uc?export=download&id=1AbC_dEf-9"
    assert n("  https://example.com/direct.jpg  ") == "https://example.com/direct.jpg"


def test_link_is_downloaded_and_saved(client, monkeypatch):
    seen = []

    def fake_get(url, referer=None):
        seen.append(url)
        return picture((10, 120, 200)), "image/jpeg", url

    monkeypatch.setattr(lib, "_http_get", fake_get)
    res = client.post("/api/images/from-link", json={
        "url": "https://www.google.com/imgres?imgurl=https%3A%2F%2Fexample.com%2Fvienna.jpg&tbnid=1", "country": "Austria", "place": "Vienna"})
    assert res.status_code == 200, res.text
    image = res.json()["image"]
    assert seen == ["https://example.com/vienna.jpg"]
    assert (image["country"], image["place"], image["source_url"]) == ("Austria", "Vienna", "https://example.com/vienna.jpg")
    # the picture itself is now stored in the database, so it works without the website
    assert client.get(image["file_url"]).status_code == 200


def test_page_link_uses_the_pages_main_picture(client, monkeypatch):
    html = b'<html><head><meta property="og:image" content="https://cdn.example.com/p.jpg?a=1&amp;b=2"></head></html>'
    calls = []

    def fake_get(url, referer=None):
        calls.append(url)
        if url.endswith("/page"):
            return html, "text/html", url
        return picture(), "image/jpeg", url

    monkeypatch.setattr(lib, "_http_get", fake_get)
    res = client.post("/api/images/from-link", json={"url": "https://example.com/page", "country": "Germany", "place": ""})
    assert res.status_code == 200, res.text
    assert calls == ["https://example.com/page", "https://cdn.example.com/p.jpg?a=1&b=2"]

    monkeypatch.setattr(lib, "_http_get", lambda url, referer=None: (b"<html>no picture here</html>", "text/html", url))
    bad = client.post("/api/images/from-link", json={"url": "https://example.com/other", "country": "Germany"})
    assert bad.status_code == 400 and "Copy image address" in bad.json()["detail"]


def test_pasted_picture_data_is_accepted(client):
    import base64

    link = "data:image/png;base64," + base64.b64encode(picture()).decode()
    res = client.post("/api/images/from-link", json={"url": link, "country": "France", "place": "Paris"})
    assert res.status_code == 200 and res.json()["image"]["country"] == "France"


def test_private_addresses_are_never_fetched():
    for url in ("http://127.0.0.1/a.jpg", "http://localhost/a.jpg", "http://10.0.0.5/a.jpg",
                "http://169.254.169.254/latest/meta-data", "http://192.168.1.1/x.png", "http://[::1]/x.png"):
        with pytest.raises(lib.ImageError):
            lib.assert_public_url(url)
    with pytest.raises(lib.ImageError):
        lib.assert_public_url("ftp://example.com/a.jpg")


# --- manual photos in the PDF ---------------------------------------------------------------------------------------

def _files(tmp_path, names):
    items = []
    for i, (place, country) in enumerate(names):
        path = tmp_path / f"{i}.jpg"
        Image.new("RGB", (900, 600), (30 + i * 20, 90, 150)).save(path, format="JPEG")
        items.append({"path": path, "place": place, "country": country})
    return items


def test_manual_photos_follow_place_names_then_selection_order(tmp_path):
    days = [
        {"day_number": 1, "title": "Vienna arrival", "destination_city": "Vienna", "activities": [{"title": "Schonbrunn Palace"}]},
        {"day_number": 2, "title": "Salzburg", "destination_city": "Salzburg", "activities": []},
        {"day_number": 3, "title": "Munich", "destination_city": "Munich", "activities": []},
    ]
    items = _files(tmp_path, [("Cover view", "Austria"), ("Marienplatz", "Germany"), ("Mirabell Gardens", "Austria"),
                              ("Schönbrunn Palace", "Austria"), ("Salzburg", "Austria")])
    photos = g._manual_photos(items, days)
    names = {n: [Path(p).name for p, _c in lst] for n, lst in photos["days"].items()}
    assert Path(photos["cover"]).name == "0.jpg"  # the first picture selected is the cover
    assert names[1][0] == "3.jpg"  # Schönbrunn Palace is named in day 1
    assert names[2][0] == "4.jpg"  # "Salzburg"
    assert photos["days"][1][0][1] == "Schönbrunn Palace"  # the caption is the picture's own place
    assert photos["credits"] == [] and photos["manual"] is True
    used = {Path(p).name for lst in photos["days"].values() for p, _c in lst} | {Path(photos["cover"]).name}
    assert used <= {f"{i}.jpg" for i in range(5)}  # nothing but the selected pictures


def test_manual_pdf_uses_only_selected_pictures_and_never_looks_online(tmp_path, monkeypatch):
    def no_lookup(*a, **k):
        raise AssertionError("manual mode must not search for photos")

    monkeypatch.setattr(g.photo_lookup, "find_photos", no_lookup)
    items = _files(tmp_path, [("Rozafa Castle", "Albania"), ("Kotor", "Montenegro"), ("Budva", "Montenegro")])
    for item, colour in zip(items, [(0, 200, 0), (200, 0, 200), (0, 200, 200)]):  # easy to spot on the page
        Image.new("RGB", (900, 600), colour).save(item["path"], format="JPEG")
    path = g.generate_itinerary_pdf(copy.deepcopy(ADRIATIC), "test_manual_photos.pdf", "europe", online_photos=True,
                                    manual_photos=items)
    try:
        with fitz.open(str(path)) as doc:
            assert len(doc) == 10
            text = "\n".join(p.get_text() for p in doc)
            assert "PHOTOGRAPHY SOURCES" not in text  # no outside photo credits: these are the company's own pictures
            day1 = doc[2].get_pixmap(dpi=36)
            r, gr, b = day1.pixel(day1.width // 2, int(day1.height * 0.2))[:3]
            assert gr > 150 and r < 90 and b < 90  # Day 1 (Shkoder / Rozafa) shows the green Rozafa Castle picture
    finally:
        path.unlink(missing_ok=True)


def test_pdf_endpoint_manual_mode(client):
    made = client.post("/api/itineraries/generate-from-form", json={
        "destination_country": "Austria", "destination_cities": "Vienna, Salzburg", "arrival_date": "2027-05-01",
        "num_days": 3, "num_nights": 2})
    assert made.status_code == 200, made.text
    itin_id = made.json()["id"]

    none_chosen = client.post(f"/api/itineraries/{itin_id}/pdf", json={"photo_mode": "manual", "image_ids": []})
    assert none_chosen.status_code == 400 and "Select at least one picture" in none_chosen.json()["detail"]

    ids = [upload(client, "Austria", "Vienna", picture((10, 10, 90))).json()["image"]["id"],
           upload(client, "Austria", "Salzburg", picture((90, 10, 10))).json()["image"]["id"]]
    ok = client.post(f"/api/itineraries/{itin_id}/pdf", json={"photo_mode": "manual", "image_ids": ids + [99999]})
    assert ok.status_code == 200, ok.text
    try:
        pdf = client.get(ok.json()["download_url"])
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
        with fitz.open(stream=pdf.content, filetype="pdf") as doc:
            assert any(page.get_images() for page in doc)
    finally:
        (PDF_STORAGE_DIR / ok.json()["filename"]).unlink(missing_ok=True)
