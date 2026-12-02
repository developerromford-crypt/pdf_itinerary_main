import os
import tempfile

# Tests use a throwaway SQLite file, never the real Neon database.
os.environ["APP_ENV"] = "test"
os.environ["STAFF_PASSWORD"] = ""  # tests call the API directly, without the hosted-site password
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.gettempdir(), "romford_pytest.db").replace("\\", "/")
os.environ["DATABASE_URL_UNPOOLED"] = ""  # the app prefers this one; blank it so .env's Neon URL is never used


def _assert_not_neon():
    from backend.database import engine

    assert engine.dialect.name == "sqlite", "Tests must never connect to the real Neon database"

# Tests never call the photo service; PDFs use local library photos or brand panels only.
os.environ["PDF_ONLINE_IMAGES"] = "false"

# Tests never call a real AI provider with the real keys from .env (environment variables
# override .env). AI-dependent tests stub the AI or exercise the offline fallback.
for _key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OMNIROUTE_API_KEY"):
    os.environ[_key] = ""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.database import Base, get_db
from backend.main import app

_assert_not_neon()


@pytest.fixture(scope="function")
def db_session(tmp_path):
    db_file = tmp_path / "test_romford.db"
    engine = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture(scope="function")
def client(db_session):
    def _override_get_db():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
