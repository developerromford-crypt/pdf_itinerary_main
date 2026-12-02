from backend.config import PDF_STORAGE_DIR
from backend.services.destinations import build_itinerary_filename, resolve_destination_mapping


def test_destination_mapping_and_safe_filenames(db_session):
    assert resolve_destination_mapping(db_session, "Switzerland")["region_name"] == "EUROPE"
    assert resolve_destination_mapping(db_session, "Montenegro")["pdf_template"] == "europe"
    assert resolve_destination_mapping(db_session, "Thailand")["region_name"] == "FAR EAST"
    assert resolve_destination_mapping(db_session, "Thailand")["pdf_template"] == "thailand_malaysia"
    assert resolve_destination_mapping(db_session, "Kenya")["region_name"] == "AFRICA"
    assert resolve_destination_mapping(db_session, "Uzbekistan")["region_name"] == "CENTRAL ASIA"
    assert resolve_destination_mapping(db_session, "Antarctica")["region_name"] == "OTHER"

    assert build_itinerary_filename("Switzerland", 7, "2027-06-10", 1) == "Switzerland_7Days_Jun2027_v1.pdf"


def test_pdf_generation_without_drive(client):
    resp = client.post(
        "/api/itineraries/generate-from-form",
        json={
            "destination_country": "Thailand",
            "destination_cities": "Bangkok, Phuket",
            "arrival_date": "2027-11-01",
            "num_days": 4,
            "num_nights": 3,
        },
    )
    assert resp.status_code == 200, resp.text
    itin_id = resp.json()["id"]

    pdf_resp = client.post(f"/api/itineraries/{itin_id}/pdf", json={})
    assert pdf_resp.status_code == 200
    data = pdf_resp.json()
    try:
        assert "drive_upload" not in data
        assert data["template_used"] == "thailand_malaysia"
        assert data["filename"] == "Thailand_4Days_Nov2027_v1.pdf"

        dl = client.get(data["download_url"])
        assert dl.status_code == 200
        assert dl.headers["content-type"] == "application/pdf"
        assert len(dl.content) > 1000
    finally:
        (PDF_STORAGE_DIR / data["filename"]).unlink(missing_ok=True)


def test_drive_and_backup_endpoints_are_gone(client):
    assert client.get("/api/drive/mappings").status_code == 404
    assert client.get("/api/backups").status_code == 404
    assert client.get("/api/status/database").json()["connected"] is True
