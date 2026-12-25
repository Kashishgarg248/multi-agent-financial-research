from app.graph import END, StateGraph
from app.services import bm25, store
from app.services.chunker import chunk_pages


def test_chunks_never_span_pages_and_keep_table_rows():
    pages = [{"page": 3, "text": "NOTE 5 BORROWINGS\n" + "word " * 600}, {"page": 4, "text": "x " * 100}]
    chunks = chunk_pages(pages, 250, 40)
    assert {c["page"] for c in chunks} == {3, 4}
    assert all(len(c["text"].split()) <= 250 for c in chunks)
    page = {"page": 1, "text": "CONSOLIDATED BALANCE SHEET\nTotal assets | 2,000 | 1,800"}
    (chunk,) = chunk_pages([page])
    assert "Total assets | 2,000 | 1,800" in chunk["text"].splitlines() and chunk["section"].startswith("CONSOLIDATED")


def test_graph_routes_and_stops():
    g = StateGraph()
    g.add_node("a", lambda s: {"x": s["x"] + 1})
    g.add_node("b", lambda s: {"x": s["x"] * 10})
    g.set_entry_point("a")
    g.add_conditional_edges("a", lambda s: "go" if s["x"] > 0 else "halt", {"go": "b", "halt": END})
    g.add_edge("b", END)
    run = g.compile()
    assert run.invoke({"x": 1})["x"] == 20 and run.invoke({"x": -5})["x"] == -4


class _C:
    def __init__(self, text):
        self.tf, self.length = bm25.term_freqs(text)


def test_bm25_ranks_the_relevant_chunk_first_and_handles_plurals():
    chunks = [_C("The company hired engineers and opened offices"),
              _C("Total borrowing 450 500 long term debt"),
              _C("Revenue from operations 1000 800")]
    assert bm25.rank("borrowings", chunks)[0][0] == 1
    assert bm25.rank("revenue from operations", chunks)[0][0] == 2
    assert bm25.rank("zzz unknown", chunks) == []


def test_page_text_merges_overlapping_chunks():
    from app import db
    # use the store helper on in-memory style data through the real tables
    import tempfile, os
    from app.config import settings
    old = settings.db_path
    settings.db_path = os.path.join(tempfile.mkdtemp(), "m.db")
    try:
        db.init_db()
        db.execute("INSERT INTO documents(id, filename, file_path) VALUES (1,'a','a')")
        db.execute("INSERT INTO chunks(document_id,page,text) VALUES (1,1,'l1\nl2\nl3')")
        db.execute("INSERT INTO chunks(document_id,page,text) VALUES (1,1,'l3\nl4')")
        assert store.page_text(1, 1) == "l1\nl2\nl3\nl4"
    finally:
        settings.db_path = old
