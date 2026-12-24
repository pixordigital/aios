"""4xx provider errors must fail fast with the provider's own reason.

Regression (2026-12-24): agents verified against free OpenRouter models
excluded by account guardrails returned 404; the dashboard showed httpx's
raw '404 Not Found ... developer.mozilla.org' text after 4 pointless
retries, overflowing the mobile agents table.
"""

import httpx
import pytest

from aios.core.deployment import _clean
from aios.core.providers import LLMError, OpenRouterProvider, _retry


def test_clean_strips_mozilla_boilerplate():
    raw = ("Client error '404 Not Found' for url 'https://x' "
           "For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/404")
    assert _clean(raw) == "Client error '404 Not Found' for url 'https://x'"


class _FakeResp:
    status_code = 404

    def json(self):
        return {"error": {"message": "Free model training violation (account settings)", "code": 404}}


class _FakeClient:
    def __init__(self, *a, **kw):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, *a, **kw):
        return _FakeResp()


@pytest.mark.asyncio
async def test_openrouter_404_surfaces_guardrail_reason(monkeypatch):
    monkeypatch.setattr("aios.core.providers.httpx.AsyncClient", _FakeClient)
    with pytest.raises(LLMError) as ei:
        await OpenRouterProvider("k").chat(
            [{"role": "user", "content": "hi"}], model="x/free:free")
    assert "Free model training violation" in str(ei.value)
    assert "mozilla" not in str(ei.value).lower()


class _FakeStreamResp:
    status_code = 200

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def aiter_lines(self):
        yield 'data: {"choices":[{"delta":{"content":"OK"}}]}'
        yield "data: [DONE]"


class _RecordingClient:
    last_method = None
    last_url = None

    def __init__(self, *a, **kw):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, **kw):
        type(self).last_method, type(self).last_url = "POST", url

        class R:
            status_code = 200

            def json(self):
                return {"choices": [{"message": {"content": "OK"}}]}

        return R()

    def stream(self, method, url, **kw):
        type(self).last_method, type(self).last_url = method, url
        return _FakeStreamResp()


@pytest.mark.asyncio
async def test_openrouter_chat_sends_only_post(monkeypatch):
    monkeypatch.setattr("aios.core.providers.httpx.AsyncClient", _RecordingClient)
    p = OpenRouterProvider("k")
    await p.chat([{"role": "user", "content": "hi"}], model="x:free")
    assert _RecordingClient.last_method == "POST"
    assert _RecordingClient.last_url.endswith("/chat/completions")
    _RecordingClient.last_method = None
    async for _ in p.chat_stream([{"role": "user", "content": "hi"}], model="x:free"):
        pass
    assert _RecordingClient.last_method == "POST"  # never GET (route is POST-only)


@pytest.mark.asyncio
async def test_retry_does_not_retry_404():
    calls = 0
    req = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    resp = httpx.Response(404, request=req)

    async def fn():
        nonlocal calls
        calls += 1
        raise httpx.HTTPStatusError("404 Not Found For more information check: https://developer.mozilla.org/x", request=req, response=resp)

    with pytest.raises(LLMError) as ei:
        await _retry(fn, OpenRouterProvider, "x/free:free")
    assert calls == 1
    assert "mozilla" not in str(ei.value).lower()
    assert "://" not in str(ei.value)  # no endpoint URL to open in a browser
