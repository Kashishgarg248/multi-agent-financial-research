import re

HEADING_RE = re.compile(
    r"^(?:(?:note|item|section|part)\s+\d+[a-z]?[.:\-\s].{0,80}|[A-Z][A-Z &,/\-]{6,80})$", re.I
)


def _find_heading(text: str) -> str | None:
    for line in text.splitlines()[:8]:
        line = line.strip()
        if 6 < len(line) < 90 and HEADING_RE.match(line) and (line.isupper() or line.lower().startswith(("note", "item", "section", "part"))):
            return line
    return None


def _split_long(line: str, size: int) -> list[str]:
    words = line.split()
    return [" ".join(words[i:i + size]) for i in range(0, len(words), size)] or [""]


def chunk_pages(pages: list[dict], chunk_words: int = 250, overlap: int = 40) -> list[dict]:
    """Page-aware, line-preserving chunking.
    - A chunk never spans pages, so every chunk has an exact page citation.
    - Line breaks are kept, so a table row such as 'Revenue from operations | 1,53,670 | 1,46,767'
      stays on one line and quotes can be copied and verified verbatim.
    - The last lines of a chunk are repeated at the start of the next one (overlap)."""
    chunks, section = [], None
    for p in pages:
        section = _find_heading(p["text"]) or section
        lines = []
        for raw in p["text"].splitlines():
            raw = raw.strip()
            if raw:
                lines += _split_long(raw, chunk_words) if len(raw.split()) > chunk_words else [raw]
        buf, count, fresh = [], 0, False

        def emit():
            chunks.append({"page": p["page"], "section": section, "text": "\n".join(buf)})

        for line in lines:
            w = len(line.split())
            if buf and count + w > chunk_words:
                emit()
                carry, c = [], 0
                for prev in reversed(buf):
                    pw = len(prev.split())
                    if c + pw > overlap:
                        break
                    carry.insert(0, prev)
                    c += pw
                if c + w > chunk_words:   # overlap would push the new chunk over the limit
                    carry, c = [], 0
                buf, count, fresh = carry, c, False
            buf.append(line)
            count += w
            fresh = True
        if buf and fresh:
            emit()
    return chunks
