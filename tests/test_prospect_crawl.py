"""ProspectCrawl Fase 3: arq job + job id + poll (map/scrape/crawl)."""

import pytest

import aios.core.prospect_crawl as pc
from aios.core.prospect_crawl import (
    ProspectCrawlError,
    _validate,
    get_prospect_crawl_state,
    run_prospect_crawl,
    start_prospect_crawl,
)


class _Job:
    job_id = "arq-job-1"


@pytest.fixture(autouse=True)
def _memory(monkeypatch):
    """Force the in-memory state store; Redis is not available in tests."""
    pc._MEM.clear()

    async def _no_redis():
        return None

    monkeypatch.setattr(pc, "_redis", _no_redis)
    yield
    pc._MEM.clear()


def test_validate_rejects_bad_mode_and_missing_args():
    with pytest.raises(ProspectCrawlError, match="mode must be"):
        _validate("bogus", "https://x.test", "")
    with pytest.raises(ProspectCrawlError, match="requires website"):
        _validate("map", "", "")
    with pytest.raises(ProspectCrawlError, match="requires url"):
        _validate("scrape", "https://x.test", "")


@pytest.mark.asyncio
async def test_start_map_queues_arq_job(monkeypatch):
    calls = []

    async def _enqueue(name, payload, **kwargs):
        calls.append((name, payload, kwargs))
        return _Job()

    monkeypatch.setattr(pc, "enqueue_task", _enqueue)

    state = await start_prospect_crawl("map", website="https://x.test")
    assert state["status"] == "queued"
    assert state["mode"] == "map"
    assert state["runner"] == "redis"
    assert len(calls) == 1
    name, payload, kwargs = calls[0]
    assert name == "aios.tasks.jobs.prospect_crawl_job"
    assert payload["mode"] == "map"
    assert payload["website"] == "https://x.test"
    assert kwargs["_job_timeout"] == 900

    stored = await get_prospect_crawl_state(state["job_id"])
    assert stored is not None and stored["status"] == "queued"


@pytest.mark.asyncio
async def test_start_rejects_invalid_mode(monkeypatch):
    with pytest.raises(ProspectCrawlError, match="mode must be"):
        await start_prospect_crawl("bogus", website="https://x.test")


@pytest.mark.asyncio
async def test_run_map_done_with_fake_map_site(monkeypatch):
    async def _fake_map_site(website, deadline=None):
        return {"website": website, "urls": [], "source": "sitemap"}

    monkeypatch.setattr("aios.tools.br_enrich.map_site", _fake_map_site)

    state = await start_prospect_crawl("map", website="https://x.test")
    payload = {
        "job_id": state["job_id"],
        "mode": "map",
        "website": "https://x.test",
        "url": "",
        "max_pages": 8,
    }
    final = await run_prospect_crawl(payload)
    assert final["status"] == "done"
    assert final["result"]["source"] == "sitemap"
    stored = await get_prospect_crawl_state(state["job_id"])
    assert stored["status"] == "done"
    assert stored["result"]["source"] == "sitemap"


@pytest.mark.asyncio
async def test_run_scrape_uses_page_text(monkeypatch):
    import httpx

    class _FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    async def _fake_get(client, url):
        return {"status": 200, "url": url,
                "body": "<html><body><p>Olá mundo</p></body></html>",
                "content_type": "text/html"}

    def _fake_page_text(html):
        return "Olá mundo"

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: _FakeClient())
    monkeypatch.setattr("aios.tools.br_enrich._get", _fake_get)
    monkeypatch.setattr("aios.tools.br_enrich._page_text", _fake_page_text)

    payload = {
        "job_id": "pc:1",
        "mode": "scrape",
        "website": "",
        "url": "https://x.test/",
        "max_pages": 8,
    }
    pc._MEM["pc:1"] = {
        "job_id": "pc:1", "mode": "scrape", "status": "queued",
        "started_at": pc._now(), "finished_at": None,
        "website": "", "url": "https://x.test/", "max_pages": 8, "result": None,
    }
    final = await run_prospect_crawl(payload)
    assert final["status"] == "done"
    assert final["result"]["text"] == "Olá mundo"
    assert final["result"]["status"] == "ok"
