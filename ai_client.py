"""
ai_client.py — Multi-provider AI abstraction for Career-Ops
============================================================
Supported providers:
  - anthropic  → Anthropic Claude (API key required)
  - openai     → OpenAI (API key required)
  - ollama     → Ollama local server (no key needed, base_url required)

Settings are persisted in config/ai_settings.json.
"""

import json
import os
from pathlib import Path

SETTINGS_PATH = Path(__file__).parent / "config" / "ai_settings.json"

DEFAULT_SETTINGS = {
    "provider": "anthropic",
    "anthropic": {
        "api_key": "",
        "model": "claude-haiku-4-5-20251001",
    },
    "openai": {
        "api_key": "",
        "model": "gpt-4o-mini",
    },
    "ollama": {
        "base_url": "http://localhost:11434",
        "model": "llama3.2",
    },
}

ANTHROPIC_MODELS = [
    "claude-haiku-4-5-20251001",
    "claude-sonnet-4-6",
    "claude-opus-4-7",
    "claude-3-5-haiku-20241022",
    "claude-3-5-sonnet-20241022",
]

OPENAI_MODELS = [
    "gpt-4o-mini",
    "gpt-4o",
    "gpt-4-turbo",
    "gpt-3.5-turbo",
]


def load_settings() -> dict:
    """Load AI settings, falling back to env vars then defaults."""
    settings = json.loads(json.dumps(DEFAULT_SETTINGS))  # deep copy

    if SETTINGS_PATH.exists():
        try:
            saved = json.loads(SETTINGS_PATH.read_text())
            # Merge saved into defaults so new keys survive upgrades
            for key, val in saved.items():
                if isinstance(val, dict) and key in settings:
                    settings[key].update(val)
                else:
                    settings[key] = val
        except Exception:
            pass

    # Env-var overrides — backwards compat for Render environment variables
    env_anthropic = os.environ.get("ANTHROPIC_API_KEY", "")
    if env_anthropic and not settings["anthropic"]["api_key"]:
        settings["anthropic"]["api_key"] = env_anthropic

    env_openai = os.environ.get("OPENAI_API_KEY", "")
    if env_openai and not settings["openai"]["api_key"]:
        settings["openai"]["api_key"] = env_openai

    return settings


def save_settings(settings: dict) -> None:
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(json.dumps(settings, indent=2))


def get_active_provider(settings: dict | None = None) -> str:
    if settings is None:
        settings = load_settings()
    return settings.get("provider", "anthropic")


def has_valid_config(settings: dict | None = None) -> bool:
    """Return True if the active provider has enough config to make a call."""
    if settings is None:
        settings = load_settings()
    p = settings.get("provider", "anthropic")
    if p == "anthropic":
        return bool(settings["anthropic"].get("api_key") or os.environ.get("ANTHROPIC_API_KEY"))
    if p == "openai":
        return bool(settings["openai"].get("api_key"))
    if p == "ollama":
        return bool(settings["ollama"].get("base_url") and settings["ollama"].get("model"))
    return False


def stream_chat(system_prompt: str, user_message: str, settings: dict | None = None):
    """
    Generator that yields text chunks from the active AI provider.
    Raises ValueError if provider is not configured.
    """
    if settings is None:
        settings = load_settings()

    provider = settings.get("provider", "anthropic")

    if provider == "anthropic":
        yield from _stream_anthropic(system_prompt, user_message, settings["anthropic"])

    elif provider == "openai":
        yield from _stream_openai(system_prompt, user_message, settings["openai"])

    elif provider == "ollama":
        yield from _stream_ollama(system_prompt, user_message, settings["ollama"])

    else:
        raise ValueError(f"Unknown provider: {provider}")


def _stream_anthropic(system_prompt: str, user_message: str, cfg: dict):
    import anthropic as ac
    key = cfg.get("api_key") or os.environ.get("ANTHROPIC_API_KEY", "")
    if not key:
        raise ValueError("Anthropic API key not configured. Go to Settings → AI Provider.")
    model = cfg.get("model") or "claude-haiku-4-5-20251001"
    client = ac.Anthropic(api_key=key)
    with client.messages.stream(
        model=model,
        max_tokens=4096,
        system=system_prompt,
        messages=[{"role": "user", "content": user_message}],
    ) as stream:
        for chunk in stream.text_stream:
            yield chunk


def _stream_openai(system_prompt: str, user_message: str, cfg: dict):
    from openai import OpenAI
    key = cfg.get("api_key", "")
    if not key:
        raise ValueError("OpenAI API key not configured. Go to Settings → AI Provider.")
    model = cfg.get("model") or "gpt-4o-mini"
    client = OpenAI(api_key=key)
    stream = client.chat.completions.create(
        model=model,
        max_tokens=4096,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ],
        stream=True,
    )
    for chunk in stream:
        delta = chunk.choices[0].delta.content
        if delta:
            yield delta


def _stream_ollama(system_prompt: str, user_message: str, cfg: dict):
    # Ollama exposes an OpenAI-compatible endpoint
    from openai import OpenAI
    base_url = (cfg.get("base_url") or "http://localhost:11434").rstrip("/") + "/v1"
    model = cfg.get("model") or "llama3.2"
    client = OpenAI(api_key="ollama", base_url=base_url)
    stream = client.chat.completions.create(
        model=model,
        max_tokens=4096,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ],
        stream=True,
    )
    for chunk in stream:
        delta = chunk.choices[0].delta.content
        if delta:
            yield delta
