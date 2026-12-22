"""ProspectCrawl HTTP facade (Fase 3): map/scrape/crawl as arq jobs.

Endpoints: POST /api/prospectcrawl/start {mode, website?, url?, max_pages?}
GET /api/prospectcrawl/{job_id} -> state (queued/running/done + result).
Job id + poll, reusando o padrão arq chunked (aios.core.fleet_verify).
"""

import asyncio
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from aios.tasks.queue import enqueue_task, get_redis_pool

logger = logging.getLogger(__name__)

STATE_TTL_SECONDS = 86_400

_MEM: dict[str, dict] = {}
_TASKS: set[asyncio.Task] = set()

JOB_FN = "aios.tasks.jobs.prospect_crawl_job"


class ProspectCrawlError(ValueError):
    pass


def _key(job_id: str) -> str:
    return f"aios:prospect_crawl:{job_id}"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _redis():
    try:
        return await get_redis_pool()
    except Exception:
        return None


async def _save(state: dict) -> None:
    _MEM[state["job_id"]] = state
    pool = await _redis()
    if pool is not None:
        try:
            await pool.set(_key(state["job_id"]), json.dumps(state), ex=STATE_TTL_SECONDS)
        except Exception:
            logger.warning("prospect_crawl: redis state write failed", exc_info=True)


async def get_prospect_crawl_state(job_id: str) -> dict | None:
    pool = await _redis()
    if pool is not None:
        try:
            raw = await pool.get(_key(job_id))
            if raw:
                state = json.loads(raw)
                if isinstance(state, dict):
                    return state
        except Exception:
            logger.warning("prospect_crawl: redis state read failed", exc_info=True)
    state = _MEM.get(job_id)
    if state and state.get("finished_at"):
        try:
            finished = datetime.fromisoformat(state["finished_at"])
            if datetime.now(timezone.utc) - finished > timedelta(seconds=STATE_TTL_SECONDS):
                _MEM.pop(job_id, None)
                return None
        except ValueError:
            pass
    return state


def _validate(mode: str, website: str, url: str) -> None:
    mode = (mode or "").strip().lower()
    if mode not in {"map", "scrape", "crawl"}:
        raise ProspectCrawlError("mode must be one of map|scrape|crawl")
    if mode in {"map", "crawl"} and not (website or "").strip():
        raise ProspectCrawlError(f"{mode} requires website")
    if mode == "scrape" and not (url or "").strip():
        raise ProspectCrawlError("scrape requires url")


async def start_prospect_crawl(mode: str, website: str = "", url: str = "", max_pages: int = 8) -> dict:
    """Queue one ProspectCrawl run (map/scrape/crawl). Returns the state."""
    _validate(mode, website, url)
    job_id = f"pc:{uuid.uuid4().hex[:12]}"
    payload = {
        "job_id": job_id,
        "mode": (mode or "").strip().lower(),
        "website": (website or "").strip(),
        "url": (url or "").strip(),
        "max_pages": max(1, int(max_pages or 8)),
    }
    state: dict[str, Any] = {
        "job_id": job_id,
        "mode": payload["mode"],
        "status": "queued",
        "started_at": _now(),
        "finished_at": None,
        "website": payload["website"],
        "url": payload["url"],
        "max_pages": payload["max_pages"],
        "result": None,
    }
    await _save(state)

    job = await enqueue_task(JOB_FN, payload, _job_timeout=900)
    if job is None:
        # No Redis: run in this process so a single-node install still works.
        state["runner"] = "in-process"
        await _save(state)
        task = asyncio.create_task(run_prospect_crawl(payload))
        _TASKS.add(task)
        task.add_done_callback(_TASKS.discard)
    else:
        state["runner"] = "redis"
        await _save(state)
    return state


async def run_prospect_crawl(payload: dict) -> dict:
    """ARQ job body (also used by the in-process fallback)."""
    job_id = payload["job_id"]
    state = await get_prospect_crawl_state(job_id) or {
        "job_id": job_id,
        "mode": payload.get("mode"),
        "status": "queued",
        "started_at": _now(),
        "finished_at": None,
        "website": payload.get("website") or "",
        "url": payload.get("url") or "",
        "max_pages": payload.get("max_pages") or 8,
        "result": None,
    }
    state["status"] = "running"
    await _save(state)

    mode = state["mode"]
    try:
        if mode == "map":
            from aios.tools.br_enrich import map_site

            result = await map_site(state["website"])
        elif mode == "scrape":
            import httpx

            from aios.tools.br_enrich import _UA, _get, _page_text

            url = state["url"]
            async with httpx.AsyncClient(headers={"User-Agent": _UA}) as client:
                got = await _get(client, url)
            if got.get("status") != 200:
                result = {"url": url, "status": got.get("status") or "error",
                          "text": "", "error": got.get("error") or "fetch failed"}
            else:
                result = {"url": got.get("url") or url, "status": "ok",
                          "text": _page_text(got.get("body") or "")}
        else:
            from aios.tools.br_enrich import _crawl_site

            result = await _crawl_site(state["website"], max_pages=state["max_pages"])
    except Exception as exc:
        logger.exception("prospect_crawl job failed for %s", job_id)
        result = {"error": str(exc)[:300]}

    state["status"] = "done"
    state["finished_at"] = _now()
    state["result"] = result
    await _save(state)
    return state
