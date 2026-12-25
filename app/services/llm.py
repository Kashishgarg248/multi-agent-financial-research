"""OPTIONAL written answers through Google's Gemini API (free key from Google AI Studio).
Standard library only. Every caller must cope with LLMError and fall back to offline behaviour."""
import json
import time
import urllib.error
import urllib.request

from app.config import settings

BASE = "https://generativelanguage.googleapis.com/v1beta/models"


class LLMError(Exception):
    pass


def enabled() -> bool:
    return bool(settings.gemini_api_key)


def generate(system: str, user: str, max_tokens: int = 700, temperature: float = 0.2, retries: int = 2) -> str:
    payload = {"systemInstruction": {"parts": [{"text": system}]},
               "contents": [{"role": "user", "parts": [{"text": user}]}],
               "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens}}
    req = urllib.request.Request(
        f"{BASE}/{settings.chat_model}:generateContent", data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", "x-goog-api-key": settings.gemini_api_key})
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=45) as r:
                data = json.loads(r.read().decode("utf-8"))
            parts = data["candidates"][0]["content"]["parts"]
            text = "".join(p.get("text", "") for p in parts).strip()
            if not text:
                raise LLMError("The AI service returned an empty answer")
            return text
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 503) and attempt < retries:
                time.sleep(2 ** attempt)
                continue
            raise LLMError(f"AI service error {e.code}")
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt < retries:
                time.sleep(1)
                continue
            raise LLMError(f"AI service unreachable: {e}")
        except (KeyError, IndexError, ValueError):
            raise LLMError("Unexpected response from the AI service")
    raise LLMError("AI service failed")
