"""PDF text extraction with pypdf (pure Python, no compiled code)."""
import os
import re

from pypdf import PdfReader


class PDFError(Exception):
    pass


def open_pdf(path: str, max_mb: int) -> PdfReader:
    if os.path.getsize(path) > max_mb * 1024 * 1024:
        raise PDFError(f"File is larger than {max_mb} MB")
    try:
        reader = PdfReader(path, strict=False)
    except Exception as e:
        raise PDFError(f"Not a readable PDF: {e}")
    if reader.is_encrypted:
        try:
            if reader.decrypt("") == 0:
                raise PDFError("PDF is password-protected")
        except PDFError:
            raise
        except Exception as e:
            raise PDFError(f"PDF is encrypted and cannot be opened: {e}")
    try:
        n = len(reader.pages)
    except Exception as e:
        raise PDFError(f"Not a readable PDF: {e}")
    if n == 0:
        raise PDFError("PDF has no pages")
    return reader


def _page_text(page) -> str:
    try:
        text = page.extract_text(extraction_mode="layout", layout_mode_space_vertically=False)
    except Exception:
        try:
            text = page.extract_text()
        except Exception:
            return ""
    lines = []
    for line in (text or "").splitlines():
        line = line.strip()
        if line:
            lines.append(re.sub(r"[ \t]{3,}", " | ", line))   # wide gaps = table columns
    return "\n".join(lines)


def extract_pages(reader: PdfReader, progress=None) -> list[dict]:
    """Returns [{'page': 1-based, 'text': str}] for pages that contain text."""
    pages, total = [], len(reader.pages)
    for i, page in enumerate(reader.pages, start=1):
        text = _page_text(page)
        if text.strip():
            pages.append({"page": i, "text": text})
        if progress:
            progress(i, total)
    if not pages:
        raise PDFError("No extractable text (scanned PDF? OCR is not supported)")
    return pages
