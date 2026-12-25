"""A small registry that hands out citation ids (S1, S2, ...) for (document, page, verbatim text) triples.
Every agent answer carries one of these, so the UI can turn each [S#] into a clickable page reference."""
import re

from app.services import facts

_SPACE = re.compile(r"\s+")


class SourceBook:
    def __init__(self, start: int = 1):
        self._items: list[dict] = []
        self._index: dict[tuple, str] = {}
        self._next = start

    def add(self, doc: dict, page: int | None, quote: str | None, kind: str = "figure") -> str:
        quote = _SPACE.sub(" ", (quote or "")).strip()
        key = (doc["id"], page, quote[:300])
        if key in self._index:
            return self._index[key]
        sid = f"S{self._next}"
        self._next += 1
        self._index[key] = sid
        self._items.append({"id": sid, "document_id": doc["id"], "company": doc.get("company"), "fiscal_year": doc.get("fiscal_year"),
                            "page": page, "label": f"{facts.label(doc)} · p.{page}" if page else facts.label(doc),
                            "snippet": quote[:300], "kind": kind})
        return sid

    @property
    def items(self) -> list[dict]:
        return list(self._items)

    def get(self, sid: str) -> dict | None:
        return next((s for s in self._items if s["id"] == sid), None)

    def only(self, ids) -> list[dict]:
        keep = set(ids)
        return [s for s in self._items if s["id"] in keep]
