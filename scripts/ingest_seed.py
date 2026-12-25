"""Pre-load the seed annual reports and run the whole pipeline (Document > Extraction > Red Flag) on each.
  1) get the PDFs into seed_docs/:  python -m scripts.fetch_seed   (or copy them in; see seed_docs/README.md)
  2) python -m scripts.ingest_seed
The app also does step 2 by itself at start-up for any seed PDF it finds that is not loaded yet (set AUTO_SEED=0 to switch that off)."""
from app.seed import SEEDS, load as ingest  # noqa: F401  (SEEDS and ingest are re-exported for the other scripts)

if __name__ == "__main__":
    ingest()
