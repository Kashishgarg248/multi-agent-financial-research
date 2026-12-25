import pytest

from app import db
from app.config import settings
from app.server import create_app
from app.services import store


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db_path", str(tmp_path / "t.db"))
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path / "uploads"))
    monkeypatch.setattr(settings, "sync_pipeline", True)
    monkeypatch.setattr(settings, "gemini_api_key", "")
    store._cache.clear()
    app = create_app()
    app.config["TESTING"] = True
    yield app.test_client()
    store._cache.clear()
