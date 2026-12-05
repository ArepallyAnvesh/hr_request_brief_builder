"""
Optional LLM polish. Entirely optional: the app works without any key.

Works with any OpenAI-compatible chat endpoint, so you can use free options:
  - Ollama (local, no key)            http://localhost:11434/v1
  - Groq free tier                    https://api.groq.com/openai/v1
  - OpenRouter (":free" models)       https://openrouter.ai/api/v1
  - Gemini OpenAI-compat endpoint     https://generativelanguage.googleapis.com/v1beta/openai/

Model names change often; edit the model box in the sidebar if a preset is stale.
The LLM only rewrites wording. It never decides Ready/Blocked.
"""
from __future__ import annotations

import requests

PRESETS = {
    "Ollama (local, free)": {"base_url": "http://localhost:11434/v1", "model": "llama3.2", "needs_key": False},
    "Groq (free tier)": {"base_url": "https://api.groq.com/openai/v1", "model": "llama-3.1-8b-instant", "needs_key": True},
    "OpenRouter (free models)": {"base_url": "https://openrouter.ai/api/v1", "model": "meta-llama/llama-3.3-70b-instruct:free", "needs_key": True},
    "Gemini (free tier)": {"base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "model": "gemini-2.0-flash", "needs_key": True},
    "Custom": {"base_url": "", "model": "", "needs_key": True},
}

SYSTEM = (
    "You are a Forward Deployed Engineer's editor. Rewrite the text to be crisper and more "
    "polite. STRICT RULES: keep every fact, name, date and number exactly; do not add new "
    "questions, requirements or commitments; keep the same structure (same bullets / same "
    "Markdown headings); keep placeholders such as [EMAIL] or [PHONE] exactly as written; keep it short. Return only the rewritten text."
)


def polish(text: str, base_url: str, model: str, api_key: str = "", timeout: int = 40):
    """Return (new_text, error). On any problem returns (None, message) so callers keep the original."""
    if not base_url or not model:
        return None, "LLM base URL and model are required."
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    body = {
        "model": model,
        "temperature": 0.2,
        "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": text}],
    }
    try:
        r = requests.post(base_url.rstrip("/") + "/chat/completions", json=body, headers=headers, timeout=timeout)
        r.raise_for_status()
        out = r.json()["choices"][0]["message"]["content"].strip()
    except Exception as e:  # network, auth, bad JSON, rate limit...
        return None, f"LLM call failed ({type(e).__name__}); kept the rule-based draft."
    if len(out) < 0.4 * len(text):
        return None, "LLM output looked truncated; kept the rule-based draft."
    return out, None
