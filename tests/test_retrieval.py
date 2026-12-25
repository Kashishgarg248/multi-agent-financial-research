from app.services import bm25
from tests import retrieval_bench as bench


def test_expansion_improves_retrieval_and_never_hurts():
    base, better = bench.evaluate(False), bench.evaluate(True)
    assert better["recall@3"] >= base["recall@3"] and better["mrr"] > base["mrr"]
    assert better["recall@3"] >= 0.95, better["misses"]
    assert better["recall@1"] >= 0.8


def test_vectors_add_to_the_thesaurus_without_hurting_it():
    thes, hybrid = bench.evaluate(True), bench.evaluate(True, vectors=True)
    assert hybrid["mrr"] >= thes["mrr"] and hybrid["recall@3"] >= thes["recall@3"] and hybrid["recall@1"] >= 0.9


def test_thesaurus_adds_report_wording_but_keeps_the_question_words():
    assert {"borrowing", "loan"} <= set(bm25.expand("how much debt is there"))
    assert "debt" not in bm25.expand("debt")                         # words already in the question are not repeated
    assert bm25.expand("what is the weather") == []


def test_phrase_beats_scattered_words():
    exact, scattered = "The auditor noted a going concern uncertainty.", "Going to market was a concern for the auditor, the concern was minor."
    chunks = [bench.Chunk(1, *bm25.term_freqs(t)[:1], bm25.term_freqs(t)[1], t) for t in (scattered, exact)]
    assert bm25.rank("going concern", chunks, expand_terms=False)[0][0] == 1
