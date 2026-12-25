"""Pre-loaded seed company documents.

The app looks for the seed PDFs in seed_docs/ at start-up and loads, in the background, any that are present and not yet loaded, so the
workspace opens with real companies ready to use. Get the PDFs with `python -m scripts.fetch_seed` (official download links below) or copy
them in by hand. Seed documents belong to no session: every session can use them, and deleting a session never deletes them."""
import logging
import os
import shutil
import threading
import uuid

from app import db
from app.agents import document_agent
from app.config import settings
from app.orchestrator import run_ingestion_pipeline

logger = logging.getLogger(__name__)
SEED_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "seed_docs")

SEEDS = [
    # (file in seed_docs/, company, fiscal year)
    ("infosys_ar_2025.pdf", "Infosys", "FY2025"),
    ("tcs_ar_2025.pdf", "TCS", "FY2025"),
    ("reliance_ar_2025.pdf", "Reliance Industries", "FY2025"),
    ("wipro_ar_2025.pdf", "Wipro", "FY2025"),
]
# file name -> (full integrated annual report, financial statements only). Official company sites, year ended 31 March 2025.
SEED_URLS = {
    "infosys_ar_2025.pdf": ("https://www.infosys.com/investors/reports-filings/annual-report/annual/documents/infosys-ar-25.pdf",
                            "https://www.infosys.com/investors/reports-filings/annual-report/annual/documents/2024-25/consolidated.pdf"),
    "tcs_ar_2025.pdf": ("https://www.tcs.com/content/dam/tcs/investor-relations/financial-statements/2024-25/ar/annual-report-2024-2025.pdf",
                        "https://www.tcs.com/content/dam/tcs/investor-relations/financial-statements/2024-25/q4/IND%20AS/Consolidated.pdf"),
    "reliance_ar_2025.pdf": ("https://www.ril.com/reports/RIL-Integrated-Annual-Report-2024-25.pdf",
                             "https://www.ril.com/ar2024-25/pdf/Consolidated-Financial-Statements.pdf"),
    "wipro_ar_2025.pdf": ("https://www.wipro.com/content/dam/nexus/en/investor/annual-reports/2024-2025/Integrated-annual-report-2024-25.pdf",
                          "https://www.wipro.com/content/dam/nexus/en/investor/annual-reports/2024-2025/20-f-fy24-25.pdf"),
}


def pending(seeds=SEEDS, seed_dir: str = SEED_DIR) -> list[tuple]:
    """Seed PDFs that are in the folder but not loaded yet."""
    return [s for s in seeds if os.path.exists(os.path.join(seed_dir, s[0]))
            and not db.one("SELECT id FROM documents WHERE filename=? AND is_seed=1", (s[0],))]


def load(seeds=SEEDS, seed_dir: str = SEED_DIR, log=print) -> list[dict]:
    """Copies each present, not yet loaded seed PDF into the upload folder and runs the whole pipeline on it."""
    db.init_db()
    os.makedirs(settings.upload_dir, exist_ok=True)
    results = []
    for fname, company, fy in seeds:
        src = os.path.join(seed_dir, fname)
        if not os.path.exists(src):
            log(f"skip (file missing): {src}")
            continue
        if db.one("SELECT id FROM documents WHERE filename=? AND is_seed=1", (fname,)):
            log(f"skip (already loaded): {fname}")
            continue
        dst = os.path.join(settings.upload_dir, f"seed_{uuid.uuid4().hex}.pdf")
        shutil.copy(src, dst)
        doc = document_agent.create_record(file_path=dst, filename=fname, session_id=None, company=company, fiscal_year=fy, is_seed=True)
        log(f"loading {fname} ... (large reports take a few minutes)")
        run_ingestion_pipeline(doc["id"])
        d = document_agent.get_document(doc["id"])
        log(f"  -> {d['status']}: {d['page_count']} pages, {d['chunk_count']} chunks | analysis: {d['analysis_status']} "
               f"({d['metric_count']} figures, {d['flag_count']} red flags) {d['error'] or ''}")
        results.append(d)
    return results


def load_on_start(seeds=SEEDS, seed_dir: str = SEED_DIR) -> int:
    """Called by the server at start-up. Loads present seed PDFs without blocking start-up (inline when settings.sync_pipeline is set). Returns how many are queued."""
    todo = pending(seeds, seed_dir)
    if not todo or not settings.auto_seed:
        return 0
    logger.info("Loading %d seed document(s): %s", len(todo), ", ".join(s[0] for s in todo))
    run = lambda: load(todo, seed_dir, log=lambda m: logger.info(m))
    if settings.sync_pipeline:
        run()
    else:
        threading.Thread(target=run, daemon=True).start()
    return len(todo)
