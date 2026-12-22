from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from aios.core.prospect_crawl import ProspectCrawlError, get_prospect_crawl_state, start_prospect_crawl

router = APIRouter(prefix="/api/prospectcrawl", tags=["prospectcrawl"])


class StartRequest(BaseModel):
    mode: str
    website: str = ""
    url: str = ""
    max_pages: int = 8


@router.post("/start")
async def start_prospect_crawl_endpoint(req: StartRequest):
    """Queue one ProspectCrawl run (map/scrape/crawl); poll with GET /{job_id}."""
    try:
        state = await start_prospect_crawl(
            mode=req.mode,
            website=req.website,
            url=req.url,
            max_pages=req.max_pages,
        )
    except ProspectCrawlError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    return {"ok": True, "state": state}


@router.get("/{job_id}")
async def get_prospect_crawl(job_id: str):
    state = await get_prospect_crawl_state(job_id)
    if state is None:
        raise HTTPException(404, detail="job not found")
    return {"ok": True, "state": state}
