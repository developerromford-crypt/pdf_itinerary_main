import base64

from backend.config import settings


def _basic(password: str) -> dict:
    return {"Authorization": "Basic " + base64.b64encode(f"staff:{password}".encode()).decode()}


def test_staff_password_protects_everything_but_health(client, monkeypatch):
    monkeypatch.setattr(settings, "STAFF_PASSWORD", "test-only-value")

    assert client.get("/health").status_code == 200
    blocked = client.get("/api/itineraries")
    assert blocked.status_code == 401
    assert "Basic" in blocked.headers["www-authenticate"]
    assert client.get("/api/itineraries", headers=_basic("wrong")).status_code == 401
    assert client.get("/api/itineraries", headers=_basic("test-only-value")).status_code == 200


def test_no_password_configured_means_open_locally(client, monkeypatch):
    monkeypatch.setattr(settings, "STAFF_PASSWORD", "")
    assert client.get("/api/itineraries").status_code == 200
