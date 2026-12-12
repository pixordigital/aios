"""Live OpenRouter catalog used by the agent model picker."""
from aios.dashboard.app import _catalog_models


def _model(model_id, *, prompt="0.000001", completion="0.000002", created=0,
           outputs=None, context=128000):
    return {
        "id": model_id,
        "name": model_id,
        "created": created,
        "context_length": context,
        "pricing": {"prompt": prompt, "completion": completion},
        "architecture": {"output_modalities": outputs or ["text"]},
    }


def test_catalog_keeps_chat_models_and_converts_price_per_million():
    rows = _catalog_models([_model("google/gemini-4-hydrogen", created=10)])
    assert rows == [{
        "model": "google/gemini-4-hydrogen",
        "name": "google/gemini-4-hydrogen",
        "input": 1.0,
        "output": 2.0,
        "context": 128000,
        "created": 10,
    }]


def test_catalog_keeps_free_variants_but_drops_batch():
    rows = _catalog_models([
        _model("openai/gpt-5:batch", created=1),
        _model("openai/gpt-5:free", prompt="0", completion="0", created=2),
        _model("black-forest/image-only", outputs=["image"]),
        _model("broken/no-price", prompt=None),
        _model("openai/gpt-5", created=5),
    ])
    assert [row["model"] for row in rows] == ["openai/gpt-5", "openai/gpt-5:free"]


def test_catalog_sorts_newest_first():
    rows = _catalog_models([
        _model("old/model", created=1),
        _model("new/model", created=99),
    ])
    assert [row["model"] for row in rows] == ["new/model", "old/model"]


def test_price_map_converts_and_filters():
    from aios.core.model_select import price_map

    rows = price_map([
        _model("openai/gpt-5", prompt="0.0000001", completion="0.0000003"),
        _model("openai/gpt-5:batch"),
        _model("img/model", outputs=["image"]),
        _model("broken/model", prompt=None),
        _model("free/model:free", prompt="0", completion="0"),
        {"id": ""},
        {},
    ])
    assert rows == {"openai/gpt-5": (0.1, 0.3), "free/model:free": (0.0, 0.0)}


def test_live_price_map_uses_live_catalog(monkeypatch):
    import asyncio

    from aios.core.model_select import live_price_map

    async def fake_catalog(force=False):
        return [_model("acme/new", prompt="0.000001", completion="0.000002")]

    monkeypatch.setattr("aios.core.model_select.fetch_catalog", fake_catalog)
    assert asyncio.run(live_price_map()) == {"acme/new": (1.0, 2.0)}


def test_live_price_map_falls_back_to_static_on_outage(monkeypatch):
    import asyncio

    from aios.config import MODEL_COST_IN_OUT
    from aios.core.model_select import live_price_map

    async def boom(force=False):
        raise RuntimeError("openrouter down")

    monkeypatch.setattr("aios.core.model_select.fetch_catalog", boom)
    assert asyncio.run(live_price_map()) == dict(MODEL_COST_IN_OUT)


def test_cached_price_map_honours_ttl(monkeypatch):
    import time

    from aios.core import model_select

    monkeypatch.setitem(model_select._cache, "models", [{"id": "x/y"}])
    monkeypatch.setitem(model_select._cache, "prices", {"x/y": (1.0, 2.0)})
    monkeypatch.setitem(model_select._cache, "at", time.time())
    assert model_select.cached_price_map() == {"x/y": (1.0, 2.0)}
    monkeypatch.setitem(model_select._cache, "at", 0.0)
    assert model_select.cached_price_map() == {}


def test_api_models_adds_direct_and_local_extras(monkeypatch):
    import asyncio
    import json

    from aios.dashboard import app as dashboard

    async def fake_catalog(force=False):
        return [_model("openai/gpt-5", created=1)]

    monkeypatch.setattr("aios.core.model_select.fetch_catalog", fake_catalog)
    response = asyncio.run(dashboard.api_models())
    ids = [row["model"] for row in json.loads(response.body)]
    assert "openai/gpt-5" in ids
    assert "ollama/llama3" in ids
    assert "openai-direct/gpt-4o" in ids
