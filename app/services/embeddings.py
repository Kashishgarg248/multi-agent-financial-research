"""OPTIONAL semantic embeddings through Google's Gemini API (free key from Google AI Studio).
Uses only the standard library (urllib), so nothing compiled is installed. Without a key the system uses BM25."""
import json
import math
import time
import urllib.error
import urllib.request

from app.config import settings

BASE = "https://generativelanguage.googleapis.com/v1beta/models"


class EmbeddingError(Exception):
    pass


def enabled() -> bool:
    return bool(settings.gemini_api_key)


def _post(url: str, payload: dict, retries: int = 4) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST", headers={
        "Content-Type": "application/json", "x-goog-api-key": settings.gemini_api_key})
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 503) and attempt < retries - 1:
                time.sleep(2 ** attempt * 2)     # free tier rate limit: wait and retry
                continue
            raise EmbeddingError(f"Embedding API error {e.code}")
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt < retries - 1:
                time.sleep(2 ** attempt)
                continue
            raise EmbeddingError(f"Embedding API unreachable: {e}")
    raise EmbeddingError("Embedding API failed")


def _unit(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def embed_documents(texts: list[str], progress=None, batch: int = 50) -> list[list[float]]:
    out = []
    model = settings.embed_model
    for i in range(0, len(texts), batch):
        part = texts[i:i + batch]
        payload = {"requests": [{"model": f"models/{model}", "content": {"parts": [{"text": t[:6000]}]},
                                 "taskType": "RETRIEVAL_DOCUMENT", "outputDimensionality": settings.embed_dim}
                                for t in part]}
        res = _post(f"{BASE}/{model}:batchEmbedContents", payload)
        vecs = [e["values"] for e in res.get("embeddings", [])]
        if len(vecs) != len(part):
            raise EmbeddingError("Embedding API returned an unexpected number of vectors")
        out += [_unit(v) for v in vecs]
        if progress:
            progress(len(out), len(texts))
        time.sleep(0.5)
    return out


def embed_query(text: str) -> list[float]:
    model = settings.embed_model
    res = _post(f"{BASE}/{model}:embedContent", {
        "model": f"models/{model}", "content": {"parts": [{"text": text}]},
        "taskType": "RETRIEVAL_QUERY", "outputDimensionality": settings.embed_dim})
    return _unit(res["embedding"]["values"])
