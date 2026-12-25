"""Download the four FY2025 seed annual reports from the companies' own sites into seed_docs/.

    python -m scripts.fetch_seed                    full integrated annual reports (best: they include the auditor's report and MD&A)
    python -m scripts.fetch_seed --statements-only  the smaller financial-statements files
    python -m scripts.fetch_seed --only tcs wipro   just some companies

A report larger than the upload limit (max_upload_mb in app/config.py) is replaced by its statements-only file automatically. Files that are
already there are kept. Companies move files now and then: if a link fails, open the page listed in seed_docs/README.md and save the PDF by hand.
Run python run.py afterwards: the app loads whatever it finds in seed_docs/ at start-up."""
import argparse
import os
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.config import settings  # noqa: E402
from app.seed import SEED_DIR, SEED_URLS  # noqa: E402

UA = {"User-Agent": "Mozilla/5.0 (research-workspace seed downloader)", "Accept": "application/pdf,*/*"}


def download(url: str, dest: str, limit_mb: float, opener=urllib.request.urlopen, timeout: int = 90) -> tuple[bool, str]:
    """Saves url to dest if it is a real PDF within the size limit. Returns (ok, message). Nothing is left on disk on failure."""
    tmp = dest + ".part"
    try:
        req = urllib.request.Request(url, headers=UA)
        with opener(req, timeout=timeout) as r, open(tmp, "wb") as f:
            first, size = r.read(8), 0
            if not first.startswith(b"%PDF"):
                raise ValueError("the link did not return a PDF (the company may have moved the file)")
            f.write(first)
            size = len(first)
            while chunk := r.read(1 << 20):
                size += len(chunk)
                if size > limit_mb * 1024 * 1024:
                    raise ValueError(f"larger than the {limit_mb:g} MB upload limit")
                f.write(chunk)
        os.replace(tmp, dest)
        return True, f"{size / 1024 / 1024:.1f} MB"
    except (urllib.error.URLError, OSError, ValueError) as e:
        if os.path.exists(tmp):
            os.remove(tmp)
        return False, str(getattr(e, "reason", e))


def fetch(names=None, statements_only=False, seed_dir=SEED_DIR, opener=urllib.request.urlopen, log=print) -> dict:
    os.makedirs(seed_dir, exist_ok=True)
    out = {}
    for fname, (full, short) in SEED_URLS.items():
        key = fname.split("_")[0]
        if names and key not in names:
            continue
        dest = os.path.join(seed_dir, fname)
        if os.path.exists(dest):
            log(f"  have  {fname}")
            out[fname] = "have"
            continue
        order = [short, full] if statements_only else [full, short]
        for n, url in enumerate(order):
            ok, msg = download(url, dest, settings.max_upload_mb, opener)
            log(f"  {'ok  ' if ok else 'FAIL'}  {fname}  {'(statements only) ' if url == short else ''}{msg}")
            if ok:
                out[fname] = "ok"
                break
        else:
            out[fname] = "failed"
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--statements-only", action="store_true")
    ap.add_argument("--only", nargs="*", choices=["infosys", "tcs", "reliance", "wipro"])
    a = ap.parse_args()
    res = fetch(a.only, a.statements_only)
    bad = [k for k, v in res.items() if v == "failed"]
    print("\nAll seed documents are in seed_docs/. Start the app: python run.py" if not bad else f"\nCould not download: {', '.join(bad)}. See seed_docs/README.md for the pages to save them from.")
    raise SystemExit(1 if bad else 0)
