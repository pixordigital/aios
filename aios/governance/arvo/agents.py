"""ARVO-absorbed LLM shim backed by AIOS providers."""
from __future__ import annotations

import time
from typing import Any

DEFAULT_MODEL = "openai/gpt-4o-mini"


def get_provider():
    """Return an AIOS OpenRouter provider (lazy import; arvo-agnostic caller)."""
    from aios.core.providers import OpenRouterProvider

    return OpenRouterProvider()


async def generate(
    prompt: str,
    system: str = "",
    model: str | None = None,
    temperature: float = 0.2,
    provider: Any | None = None,
) -> dict:
    """Call an LLM with prompt + system; return ARVO-era shape.

    Returns {content, model, usage{prompt_tokens, completion_tokens,...}, latency_ms}.
    """
    prov = provider or get_provider()
    chosen_model = model or DEFAULT_MODEL
    messages: list[dict] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    started = time.perf_counter()
    result = await prov.chat(messages, model=chosen_model, temperature=temperature)
    latency_ms = int((time.perf_counter() - started) * 1000)

    usage_in = result.get("usage") or {}
    content = result.get("content") or ""
    return {
        "content": content,
        "model": result.get("model") or chosen_model,
        "usage": {
            "prompt_tokens": usage_in.get("prompt_tokens", usage_in.get("input_tokens", 0)) or 0,
            "completion_tokens": usage_in.get("completion_tokens", usage_in.get("output_tokens", 0)) or 0,
        },
        "latency_ms": result.get("latency_ms", latency_ms),
    }
