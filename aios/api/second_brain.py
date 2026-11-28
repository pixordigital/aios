"""Curated internal knowledge base API.

Second brain = curated internal documents, not conversation memory.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from sqlalchemy import select

from aios.api.deps import get_current_user, get_org_id
from aios.core.second_brain import (
    CURATED_KNOWLEDGE_TYPE,
    delete_curated_document,
    list_curated_documents,
    upsert_curated_document,
)
from aios.db.backend import DatabaseBackend, get_db_backend
from aios.db.models import OrganizationMembership, User

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/second-brain", tags=["second-brain"])
CURATOR_ROLES = {"admin", "org_admin", "owner"}


class CuratedDocCreate(BaseModel):
    title: str = Field(min_length=1)
    content: str = Field(min_length=1)
    scope: str
    target_agent_id: str | None = None
    anchor_agent_id: str | None = None
    owner: str = Field(min_length=1)
    version: str = Field(min_length=1)
    source: str = Field(min_length=1)
    allowed_agents: list[str] | None = None


async def _require_curator(user: User, org_id: str, db: DatabaseBackend) -> None:
    role = str(getattr(user, "role", "") or "").lower()
    if str(getattr(user, "org_id", "") or "") == str(org_id):
        if role in CURATOR_ROLES:
            return
        raise HTTPException(403, "curator role required")
    row = (
        await db.execute(
            select(OrganizationMembership.role).where(
                OrganizationMembership.user_id == user.id,
                OrganizationMembership.org_id == org_id,
            )
        )
    ).scalars().first()
    if str(row or "").lower() in CURATOR_ROLES:
        return
    raise HTTPException(403, "curator role required")


def _doc_out(row) -> dict:
    meta = row.extra_data if isinstance(row.extra_data, dict) else {}
    return {
        "id": row.id,
        "org_id": row.org_id,
        "agent_id": row.agent_id,
        "knowledge_type": row.knowledge_type,
        "key": row.key,
        "title": meta.get("title") or row.key,
        "content": row.value,
        "scope": meta.get("scope"),
        "target_agent_id": meta.get("target_agent_id"),
        "owner": meta.get("owner"),
        "version": meta.get("version"),
        "source": meta.get("source") or row.source,
        "allowed_agents": meta.get("allowed_agents") or [],
        "content_hash": meta.get("content_hash"),
        "curator_id": meta.get("curator_id"),
        "created_by_role": meta.get("created_by_role"),
        "expires_at": row.expires_at,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


@router.post("/documents")
async def create_curated_document(
    body: CuratedDocCreate,
    org_id: str = Depends(get_org_id),
    user: User = Depends(get_current_user),
    db: DatabaseBackend = Depends(get_db_backend),
):
    await _require_curator(user, org_id, db)
    title = str(body.title or "").strip()
    content = str(body.content or "").strip()
    owner = str(body.owner or "").strip()
    version = str(body.version or "").strip()
    source = str(body.source or "").strip()
    scope = str(body.scope or "").strip().lower()
    if not title or not content or not owner or not version or not source:
        raise HTTPException(400, "title, content, owner, version, source required")
    if scope not in {"org", "agent"}:
        raise HTTPException(400, "scope must be org or agent")
    target_agent_id = str(body.target_agent_id).strip() if body.target_agent_id else None
    if scope == "agent" and not target_agent_id:
        raise HTTPException(400, "target_agent_id required for agent scope")
    if scope == "org":
        target_agent_id = None

    try:
        row, updated = await upsert_curated_document(
            org_id=org_id,
            title=title,
            content=content,
            scope=scope,
            target_agent_id=target_agent_id,
            owner=owner,
            version=version,
            source=source,
            curator_id=str(user.id),
            created_by_role=str(getattr(user, "role", "") or ""),
            allowed_agents=body.allowed_agents,
            anchor_agent_id=body.anchor_agent_id,
        )
    except ValueError as e:
        msg = str(e)
        if "not found" in msg:
            raise HTTPException(422, msg)
        if "no agents" in msg:
            raise HTTPException(422, msg)
        raise HTTPException(400, msg)
    meta = row.extra_data if isinstance(row.extra_data, dict) else {}
    return {
        "id": row.id,
        "updated": updated,
        "hash": meta.get("content_hash"),
        "scope": meta.get("scope"),
        "target_agent_id": meta.get("target_agent_id"),
    }


@router.get("/documents")
async def list_curated_documents_api(
    limit: int = Query(50, ge=1, le=200),
    org_id: str = Depends(get_org_id),
    user: User = Depends(get_current_user),
    db: DatabaseBackend = Depends(get_db_backend),
):
    await _require_curator(user, org_id, db)
    rows = await list_curated_documents(org_id=org_id, limit=limit)
    return {"items": [_doc_out(r) for r in rows], "count": len(rows)}


@router.delete("/documents/{doc_id}")
async def delete_curated_document_api(
    doc_id: str,
    org_id: str = Depends(get_org_id),
    user: User = Depends(get_current_user),
    db: DatabaseBackend = Depends(get_db_backend),
):
    await _require_curator(user, org_id, db)
    deleted = await delete_curated_document(org_id=org_id, doc_id=doc_id)
    if not deleted:
        raise HTTPException(404, "document not found")
    return {"deleted": True, "id": doc_id}
