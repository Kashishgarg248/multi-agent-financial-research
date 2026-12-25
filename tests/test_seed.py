"""Pre-loaded seed documents: automatic loading at start-up, global visibility, and the downloader (with a fake network)."""
import io
import os

import pytest

from app import db, seed
from app.config import settings
from scripts import fetch_seed
from tests import reports, format_pdfs


@pytest.fixture
def seed_dir(tmp_path):
    (tmp_path / "infosys_ar_2025.pdf").write_bytes(reports.alpha_pdf(trends=True))
    (tmp_path / "wipro_ar_2025.pdf").write_bytes(format_pdfs.ifrs_translation_pdf())
    return str(tmp_path)


def test_present_seed_pdfs_are_loaded_once_and_marked_as_seed(client, seed_dir):
    assert [s[0] for s in seed.pending(seed_dir=seed_dir)] == ["infosys_ar_2025.pdf", "wipro_ar_2025.pdf"]
    assert seed.load_on_start(seed_dir=seed_dir) == 2
    docs = db.rows("SELECT d.filename, c.name AS company, d.fiscal_year, d.is_seed, d.status, d.analysis_status, d.session_id FROM documents d LEFT JOIN companies c ON c.id=d.company_id WHERE d.is_seed=1 ORDER BY d.id")
    assert [(d["company"], d["fiscal_year"], d["status"], d["analysis_status"], d["session_id"]) for d in docs] == [
        ("Infosys", "FY2025", "indexed", "done", None), ("Wipro", "FY2025", "indexed", "done", None)]
    assert seed.load_on_start(seed_dir=seed_dir) == 0 and seed.pending(seed_dir=seed_dir) == []          # idempotent


def test_seed_documents_are_available_in_every_session(client, seed_dir):
    seed.load_on_start(seed_dir=seed_dir)
    a, b = (client.post("/api/sessions", json={"name": n}).get_json()["id"] for n in ("A", "B"))
    for sid in (a, b):
        assert {d["company"] for d in client.get(f"/api/sessions/{sid}/documents").get_json()} == {"Infosys", "Wipro"}


def test_missing_files_are_skipped_and_auto_seed_can_be_switched_off(client, seed_dir, monkeypatch):
    assert seed.load_on_start(seed_dir="/nonexistent") == 0
    monkeypatch.setattr(settings, "auto_seed", False)
    assert seed.load_on_start(seed_dir=seed_dir) == 0 and db.one("SELECT COUNT(*) AS n FROM documents")["n"] == 0


def test_the_loaded_seed_works_in_every_agent(client, seed_dir):
    seed.load_on_start(seed_dir=seed_dir)
    ids = [d["id"] for d in db.rows("SELECT id FROM documents WHERE is_seed=1")]
    from app.services import e2e
    res = e2e.validate(ids)
    assert res["summary"]["all_passed"], [c for c in res["checks"] if not c["passed"]]


# ---------------------------------------------------------------- the downloader, with a fake network
class FakeResp:
    def __init__(self, data):
        self.buf = io.BytesIO(data)

    def read(self, n=-1):
        return self.buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def fake_net(routes):
    def opener(req, timeout=0):
        url = req.full_url
        if url not in routes:
            raise OSError("blocked")
        return FakeResp(routes[url])
    return opener


PDF = b"%PDF-1.4\n" + b"x" * 5000


def test_downloader_saves_pdfs_and_rejects_html_error_pages(tmp_path):
    full, short = seed.SEED_URLS["tcs_ar_2025.pdf"]
    out = fetch_seed.fetch(["tcs"], seed_dir=str(tmp_path), opener=fake_net({full: b"<html>Access denied</html>", short: PDF}), log=lambda m: None)
    assert out == {"tcs_ar_2025.pdf": "ok"} and (tmp_path / "tcs_ar_2025.pdf").read_bytes() == PDF           # fell back to the statements file
    assert not list(tmp_path.glob("*.part"))


def test_downloader_prefers_the_full_report_and_skips_files_already_there(tmp_path):
    full, short = seed.SEED_URLS["infosys_ar_2025.pdf"]
    fetch_seed.fetch(["infosys"], seed_dir=str(tmp_path), opener=fake_net({full: PDF + b"FULL", short: PDF}), log=lambda m: None)
    assert (tmp_path / "infosys_ar_2025.pdf").read_bytes().endswith(b"FULL")
    out = fetch_seed.fetch(["infosys"], seed_dir=str(tmp_path), opener=fake_net({}), log=lambda m: None)
    assert out == {"infosys_ar_2025.pdf": "have"}
    fetch_seed.fetch(["tcs"], statements_only=True, seed_dir=str(tmp_path), opener=fake_net({seed.SEED_URLS["tcs_ar_2025.pdf"][1]: PDF + b"SHORT", seed.SEED_URLS["tcs_ar_2025.pdf"][0]: PDF}), log=lambda m: None)
    assert (tmp_path / "tcs_ar_2025.pdf").read_bytes().endswith(b"SHORT")


def test_downloader_enforces_the_size_limit_and_reports_failures(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "max_upload_mb", 0.001)                                    # about 1 KB
    full, short = seed.SEED_URLS["wipro_ar_2025.pdf"]
    out = fetch_seed.fetch(["wipro"], seed_dir=str(tmp_path), opener=fake_net({full: PDF, short: PDF}), log=lambda m: None)
    assert out == {"wipro_ar_2025.pdf": "failed"} and not list(tmp_path.iterdir())
    assert fetch_seed.download("http://x", str(tmp_path / "a.pdf"), 50, fake_net({}))[0] is False
