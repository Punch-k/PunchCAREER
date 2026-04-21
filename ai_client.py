"""
ai_client.py — Multi-provider AI abstraction for Punch Resume Builder
======================================================================
Provider tiers:

  FREE (recommended):
    groq      → Groq Cloud — fastest inference, LLaMA 3.3 70B free tier
                14,400 req/day · get key at console.groq.com (no card needed)
    cerebras  → Cerebras Cloud — ultra-fast LLaMA, free tier
                get key at cloud.cerebras.ai (no card needed)

  PAID (optional):
    anthropic → Anthropic Claude
    openai    → OpenAI GPT

  LOCAL (free, your machine only):
    ollama    → Ollama local server — works on local deploy, not on Render

Settings persisted in config/ai_settings.json.
Env-var overrides: GROQ_API_KEY, CEREBRAS_API_KEY, ANTHROPIC_API_KEY, OPENAI_API_KEY
"""

import json
import os
from pathlib import Path

SETTINGS_PATH = Path(__file__).parent / "config" / "ai_settings.json"

DEFAULT_SETTINGS = {
    "provider": "groq",
    "groq": {
        "api_key": "",
        "model": "llama-3.3-70b-versatile",
    },
    "cerebras": {
        "api_key": "",
        "model": "llama-3.3-70b",
    },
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

# Ordered for UI display
PROVIDERS = [
    ("groq",      "⚡ Groq — Free & Fast (recommended)"),
    ("cerebras",  "🧠 Cerebras — Free & Ultra-fast"),
    ("anthropic", "💜 Anthropic Claude (paid)"),
    ("openai",    "🟢 OpenAI (paid)"),
    ("ollama",    "🖥️  Ollama — Local only (free)"),
]

GROQ_MODELS = [
    ("llama-3.3-70b-versatile", "LLaMA 3.3 70B — best quality"),
    ("llama-3.1-8b-instant",    "LLaMA 3.1 8B — fastest"),
    ("mixtral-8x7b-32768",      "Mixtral 8x7B — long context"),
    ("gemma2-9b-it",            "Gemma 2 9B"),
]

CEREBRAS_MODELS = [
    ("llama-3.3-70b",  "LLaMA 3.3 70B"),
    ("llama3.1-8b",    "LLaMA 3.1 8B — fastest"),
    ("llama3.1-70b",   "LLaMA 3.1 70B"),
]

ANTHROPIC_MODELS = [
    ("claude-haiku-4-5-20251001",  "Claude Haiku 4.5 — fastest/cheapest"),
    ("claude-sonnet-4-6",          "Claude Sonnet 4.6 — balanced"),
    ("claude-opus-4-7",            "Claude Opus 4.7 — most capable"),
    ("claude-3-5-haiku-20241022",  "Claude 3.5 Haiku"),
    ("claude-3-5-sonnet-20241022", "Claude 3.5 Sonnet"),
]

OPENAI_MODELS = [
    ("gpt-4o-mini", "GPT-4o Mini — cheapest"),
    ("gpt-4o",      "GPT-4o"),
    ("gpt-4-turbo", "GPT-4 Turbo"),
]


def load_settings() -> dict:
    """Load AI settings, merging saved file over defaults, then env-var overrides."""
    settings = json.loads(json.dumps(DEFAULT_SETTINGS))  # deep copy

    if SETTINGS_PATH.exists():
        try:
            saved = json.loads(SETTINGS_PATH.read_text())
            for key, val in saved.items():
                if isinstance(val, dict) and key in settings:
                    settings[key].update(val)
                else:
                    settings[key] = val
        except Exception:
            pass

    # Env-var overrides — set these in Render dashboard for zero-config deploy
    _env_overrides = {
        "groq":      "GROQ_API_KEY",
        "cerebras":  "CEREBRAS_API_KEY",
        "anthropic": "ANTHROPIC_API_KEY",
        "openai":    "OPENAI_API_KEY",
    }
    for prov, env_var in _env_overrides.items():
        val = os.environ.get(env_var, "")
        if val and not settings[prov].get("api_key"):
            settings[prov]["api_key"] = val

    return settings


def save_settings(settings: dict) -> None:
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(json.dumps(settings, indent=2))


def get_active_provider(settings: dict | None = None) -> str:
    if settings is None:
        settings = load_settings()
    return settings.get("provider", "groq")


def has_valid_config(settings: dict | None = None) -> bool:
    """Return True if the active provider has enough config to make a call."""
    if settings is None:
        settings = load_settings()
    p = settings.get("provider", "groq")
    if p in ("groq", "cerebras", "anthropic", "openai"):
        return bool(settings.get(p, {}).get("api_key") or os.environ.get({
            "groq":      "GROQ_API_KEY",
            "cerebras":  "CEREBRAS_API_KEY",
            "anthropic": "ANTHROPIC_API_KEY",
            "openai":    "OPENAI_API_KEY",
        }.get(p, "")))
    if p == "ollama":
        return bool(settings["ollama"].get("base_url") and settings["ollama"].get("model"))
    return False


def stream_chat(system_prompt: str, user_message: str, settings: dict | None = None):
    """Yield text chunks from the active AI provider."""
    if settings is None:
        settings = load_settings()
    provider = settings.get("provider", "groq")

    if provider == "groq":
        yield from _stream_openai_compat(
            system_prompt, user_message,
            api_key=settings["groq"].get("api_key") or os.environ.get("GROQ_API_KEY", ""),
            model=settings["groq"].get("model") or "llama-3.3-70b-versatile",
            base_url="https://api.groq.com/openai/v1",
            provider_name="Groq",
        )
    elif provider == "cerebras":
        yield from _stream_openai_compat(
            system_prompt, user_message,
            api_key=settings["cerebras"].get("api_key") or os.environ.get("CEREBRAS_API_KEY", ""),
            model=settings["cerebras"].get("model") or "llama-3.3-70b",
            base_url="https://api.cerebras.ai/v1",
            provider_name="Cerebras",
        )
    elif provider == "anthropic":
        yield from _stream_anthropic(system_prompt, user_message, settings["anthropic"])
    elif provider == "openai":
        yield from _stream_openai_compat(
            system_prompt, user_message,
            api_key=settings["openai"].get("api_key") or os.environ.get("OPENAI_API_KEY", ""),
            model=settings["openai"].get("model") or "gpt-4o-mini",
            base_url=None,
            provider_name="OpenAI",
        )
    elif provider == "ollama":
        base_url = (settings["ollama"].get("base_url") or "http://localhost:11434").rstrip("/") + "/v1"
        yield from _stream_openai_compat(
            system_prompt, user_message,
            api_key="ollama",
            model=settings["ollama"].get("model") or "llama3.2",
            base_url=base_url,
            provider_name="Ollama",
        )
    else:
        raise ValueError(f"Unknown provider: {provider}")


def _stream_openai_compat(system_prompt, user_message, api_key, model, base_url, provider_name):
    from openai import OpenAI
    if not api_key or api_key == "ollama" and not base_url:
        raise ValueError(f"{provider_name} API key not configured. Go to Settings → AI Provider.")
    kwargs = {"api_key": api_key}
    if base_url:
        kwargs["base_url"] = base_url
    client = OpenAI(**kwargs)
    stream = client.chat.completions.create(
        model=model,
        max_tokens=4096,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user",   "content": user_message},
        ],
        stream=True,
    )
    for chunk in stream:
        delta = chunk.choices[0].delta.content
        if delta:
            yield delta


def _stream_anthropic(system_prompt, user_message, cfg):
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
