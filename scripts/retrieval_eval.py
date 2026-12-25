"""Prints retrieval quality (recall@1, recall@3, MRR) on the labelled benchmark, without and with the finance thesaurus.

    python -m scripts.retrieval_eval"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main() -> None:
    from tests import retrieval_bench as b
    base, new, hyb = b.evaluate(False), b.evaluate(True), b.evaluate(True, vectors=True)
    print(f"\nRetrieval benchmark: {base['n']} questions over a 12-page synthetic annual report\n")
    print(f"  {'':<22}{'recall@1':>10}{'recall@3':>10}{'MRR':>8}")
    print(f"  {'plain BM25':<22}{base['recall@1']:>10.0%}{base['recall@3']:>10.0%}{base['mrr']:>8.2f}")
    print(f"  {'with finance thesaurus':<22}{new['recall@1']:>10.0%}{new['recall@3']:>10.0%}{new['mrr']:>8.2f}")
    print(f"  {'+ local vector index':<22}{hyb['recall@1']:>10.0%}{hyb['recall@3']:>10.0%}{hyb['mrr']:>8.2f}   (what the app runs by default)")
    for label, r in (("plain BM25", base), ("with thesaurus", new)):
        if r["misses"]:
            print(f"\n  still missed with {label}:")
            for q in r["misses"]:
                print(f"    - {q}")


if __name__ == "__main__":
    main()
