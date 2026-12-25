"""Settings from environment variables or a .env file. Pure Python: no third-party packages."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    path = BASE_DIR / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()


class Settings:
    def __init__(self):
        self.db_path = str(BASE_DIR / "data" / "app.db")
        self.upload_dir = str(BASE_DIR / "data" / "uploads")
        self.static_dir = str(BASE_DIR / "static")
        self.chunk_words = 250
        self.chunk_overlap = 40
        self.max_upload_mb = 50
        self.auto_seed = os.getenv("AUTO_SEED", "1") != "0"                       # load seed PDFs found in seed_docs/ at start-up
        self.vector_backend = os.getenv("VECTOR_BACKEND", "sqlite")           # sqlite (built in) or chroma (pip install chromadb)
        self.chroma_path = os.getenv("CHROMA_PATH", str(Path(__file__).resolve().parent.parent / "data" / "chroma"))
        self.recover_on_start = os.getenv("RECOVER_ON_START", "1") != "0"      # re-run work a restart cut off
        self.sync_pipeline = False          # tests run the pipeline inline instead of in a thread
        self.gemini_api_key = os.getenv("GEMINI_API_KEY", "")
        self.embed_model = os.getenv("EMBED_MODEL", "gemini-embedding-001")
        self.embed_dim = 768
        self.chat_model = os.getenv("CHAT_MODEL", "gemini-2.5-flash")


settings = Settings()
