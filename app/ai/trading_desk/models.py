"""Turns a model choice such as "ollama:llama3.1" into a client."""
from __future__ import annotations

import dataclasses

from app.ai import llm_client as llm

PROVIDERS = ("auto", "none", "ollama", "claude", "openai", "compatible")


def client_for(choice: str, *, base_url: str = "", json_mode: bool = False):
    """choice: "auto" | "none" | "ollama:<model>" | "claude:<model>" | "openai:<model>" | "compatible:<model>" """
    provider, _, model = (choice or "auto").strip().partition(":")
    provider, model = provider.lower(), model.strip()
    if provider == "none":
        return llm.NullClient()
    if provider == "ollama":
        from app.ai import ollama_settings
        s = ollama_settings.load_settings()
        s = dataclasses.replace(s, enabled=True, model=model or s.model, provider="ollama")
        return llm.OllamaTextClient(s, json_mode=json_mode)
    if provider == "compatible":
        if not base_url.lower().startswith(("http://", "https://")) or not model:
            return llm.NullClient()
        return llm.CompatibleClient(base_url, model)
    if provider in ("claude", "openai"):
        keys = llm.stored_keys()
        key = getattr(keys, f"{provider}_api_key", "") if keys else ""
        if not key:
            return llm.NullClient()
        cls = llm.AnthropicClient if provider == "claude" else llm.OpenAIClient
        return cls(key, model) if model else cls(key)
    c = llm.preferred_client()
    if isinstance(c, llm.OllamaTextClient):
        c.json_mode = json_mode
    return c


def ask(client, prompt: str, system: str) -> tuple:
    """(text, "") or ("", why). Never raises."""
    try:
        return str(client.complete(prompt, system=system)), ""
    except llm.LLMUnavailable as exc:
        return "", str(exc)
    except Exception as exc:  # noqa: BLE001 -- a broken local model must not stop the desk
        return "", f"{type(exc).__name__}: {exc}"


def test(choice: str, base_url: str = "") -> dict:
    text, why = ask(client_for(choice, base_url=base_url), "Reply with the single word READY.", "You are a connection test.")
    return {"ok": bool(text), "reply": text.strip()[:80], "error": why[:300]}
