"""Second brain (AIOS-native, fits AgentDB instead of Alan Nicolas' video flow).

- Retrieval: curated internal docs, filtered by the current query.
- Conversation ingest/consolidation: persisted as curated internal documents
  (deduped by content hash); retrieval is query-filtered, not always-on.
"""
import hashlib
import logging
import re

from sqlalchemy import select

from aios.core.agent_db import agent_db
from aios.db.backend import db_session
from aios.db.models import Agent, AgentKnowledge

logger = logging.getLogger(__name__)

CURATED_KNOWLEDGE_TYPE = "internal_document"


def _trim(value, n=400):
    return str(value or "").strip().replace("\n", " ")[:n]


def _slug(value, n=48):
    s = re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")
    return (s[:n] or "doc").strip("-")


def curated_content_hash(content: str) -> str:
    return hashlib.sha256(str(content or "").encode("utf-8")).hexdigest()


def _curated_key(*, org_id: str, scope: str, target_agent_id: str | None, title: str, content_hash: str) -> str:
    target = target_agent_id or "org"
    return (
        f"internal_doc:{org_id}:{scope}:{target}:"
        f"{_slug(title)}:{content_hash[:16]}"
    )


def _normalize_allowed_agents(value) -> list[str]:
    if not value:
        return []
    if isinstance(value, str):
        value = [value]
    out = []
    for item in value:
        s = str(item or "").strip()
        if s and s not in out:
            out.append(s)
    return out


def _curated_meta(row: AgentKnowledge) -> dict:
    extra = row.extra_data if isinstance(row.extra_data, dict) else {}
    return extra


def _curated_allowed(row: AgentKnowledge, agent_id: str) -> bool:
    meta = _curated_meta(row)
    scope = str(meta.get("scope") or "")
    if scope == "agent":
        return str(meta.get("target_agent_id") or "") == str(agent_id or "")
    if scope == "org":
        allowed = _normalize_allowed_agents(meta.get("allowed_agents"))
        return not allowed or str(agent_id or "") in allowed
    return False


def _curated_line(row: AgentKnowledge) -> str:
    meta = _curated_meta(row)
    title = str(meta.get("title") or row.key or "Documento interno").strip()
    version = str(meta.get("version") or "1").strip()
    owner = str(meta.get("owner") or "unknown").strip()
    source = str(meta.get("source") or row.source or "internal_doc").strip()
    content = _trim(row.value, 500)
    return f"- Documento interno: {title} v{version} ({owner}; {source}): {content}"


async def list_curated_documents(*, org_id: str, limit: int = 50) -> list[AgentKnowledge]:
    if not org_id:
        return []
    async with db_session() as db:
        rows = (
            await db.execute(
                select(AgentKnowledge)
                .where(
                    AgentKnowledge.org_id == org_id,
                    AgentKnowledge.knowledge_type == CURATED_KNOWLEDGE_TYPE,
                )
                .order_by(AgentKnowledge.updated_at.desc())
                .limit(max(1, min(int(limit or 50), 200)))
            )
        ).scalars().all()
        return list(rows)


async def upsert_curated_document(
    *,
    org_id: str,
    title: str,
    content: str,
    scope: str,
    target_agent_id: str | None,
    owner: str,
    version: str,
    source: str,
    curator_id: str,
    created_by_role: str,
    allowed_agents: list[str] | None = None,
    anchor_agent_id: str | None = None,
) -> tuple[AgentKnowledge, bool]:
    if not org_id:
        raise ValueError("org_id required")
    scope = str(scope or "").strip().lower()
    if scope not in {"org", "agent"}:
        raise ValueError("invalid scope")
    title = str(title or "").strip()
    content = str(content or "").strip()
    owner = str(owner or "").strip()
    version = str(version or "").strip()
    source = str(source or "").strip() or "internal_doc"
    if not title or not content or not owner or not version:
        raise ValueError("title, content, owner, version required")
    if scope == "agent" and not str(target_agent_id or "").strip():
        raise ValueError("target_agent_id required for agent scope")
    target_agent_id = str(target_agent_id).strip() if target_agent_id else None
    anchor_agent_id = str(anchor_agent_id).strip() if anchor_agent_id else None

    content_hash = curated_content_hash(content)
    key = _curated_key(
        org_id=org_id, scope=scope, target_agent_id=target_agent_id,
        title=title, content_hash=content_hash,
    )
    allowed_provided = allowed_agents is not None
    allowed = _normalize_allowed_agents(allowed_agents) if allowed_provided else None
    extra_data = {
        "kind": "internal_document",
        "scope": scope,
        "target_agent_id": target_agent_id,
        "owner": owner,
        "version": version,
        "source": source,
        "content_hash": content_hash,
        "curator_id": str(curator_id or ""),
        "created_by_role": str(created_by_role or ""),
        "title": title,
    }
    if allowed_provided:
        extra_data["allowed_agents"] = allowed

    async with db_session() as db:
        # Resolve a real Agent FK. Never write User.id into AgentKnowledge.agent_id.
        if scope == "agent":
            agent_row = await db.get(Agent, target_agent_id)
            if agent_row is None or agent_row.org_id != org_id:
                raise ValueError("target_agent_id not found in org")
            row_agent_id = target_agent_id
        else:
            target_agent_id = None
            if anchor_agent_id:
                anchor = await db.get(Agent, anchor_agent_id)
                if anchor is None or anchor.org_id != org_id:
                    raise ValueError("anchor_agent_id not found in org")
                row_agent_id = anchor.id
            else:
                anchor = (
                    await db.execute(
                        select(Agent)
                        .where(Agent.org_id == org_id)
                        .order_by(Agent.created_at.asc(), Agent.id.asc())
                        .limit(1)
                    )
                ).scalars().first()
                if anchor is None:
                    raise ValueError("org has no agents; cannot anchor org-scope document")
                row_agent_id = anchor.id

        extra_data["target_agent_id"] = target_agent_id
        extra_data["anchor_agent_id"] = row_agent_id if scope == "org" else None

        rows = (
            await db.execute(
                select(AgentKnowledge).where(
                    AgentKnowledge.org_id == org_id,
                    AgentKnowledge.knowledge_type == CURATED_KNOWLEDGE_TYPE,
                )
            )
        ).scalars().all()
        existing = None
        for row in rows:
            meta = _curated_meta(row)
            if (
                str(meta.get("scope") or "") == scope
                and str(meta.get("target_agent_id") or "") == str(target_agent_id or "")
                and str(meta.get("content_hash") or "") == content_hash
            ):
                existing = row
                break
        if existing is not None:
            merged_extra = {**(_curated_meta(existing)), **extra_data}
            if not allowed_provided:
                merged_extra["allowed_agents"] = _normalize_allowed_agents(_curated_meta(existing).get("allowed_agents"))
            existing.key = key
            existing.value = content
            existing.source = source
            existing.expires_at = None
            existing.agent_id = row_agent_id
            existing.extra_data = merged_extra
            await db.commit()
            await db.refresh(existing)
            return existing, True

        row = AgentKnowledge(
            agent_id=row_agent_id,
            org_id=org_id,
            knowledge_type=CURATED_KNOWLEDGE_TYPE,
            key=key,
            value=content,
            source=source,
            expires_at=None,
            extra_data={**extra_data, "allowed_agents": allowed if allowed_provided else []},
        )
        db.add(row)
        await db.commit()
        await db.refresh(row)
        return row, False


async def delete_curated_document(*, org_id: str, doc_id: str) -> bool:
    if not org_id or not doc_id:
        return False
    async with db_session() as db:
        row = await db.get(AgentKnowledge, doc_id)
        if row is None:
            return False
        if row.org_id != org_id or row.knowledge_type != CURATED_KNOWLEDGE_TYPE:
            return False
        await db.delete(row)
        await db.commit()
        return True


async def get_second_brain_injections(agent_id, org_id, query, top_k=3):
    """Inject curated internal docs only. No reflections/decisions/learnings."""
    curated_lines: list[str] = []
    seen_hashes: set[str] = set()
    if not org_id:
        return []
    try:
        docs = await agent_db.search_knowledge(
            org_id=org_id, knowledge_type=CURATED_KNOWLEDGE_TYPE, q=query,
            limit=max(20, int(top_k or 3) * 10)
        )
        agent_docs = []
        org_docs = []
        # Prioritize agent-specific docs before marking hashes seen, so an org doc
        # with same hash cannot hide the agent-specific doc.
        for doc in docs:
            meta = _curated_meta(doc)
            if str(meta.get("kind") or "") != "internal_document":
                continue
            if not _curated_allowed(doc, agent_id):
                continue
            scope = str(meta.get("scope") or "")
            if scope == "agent":
                agent_docs.append(doc)
            elif scope == "org":
                org_docs.append(doc)
        for doc in agent_docs + org_docs:
            meta = _curated_meta(doc)
            ch = str(meta.get("content_hash") or curated_content_hash(doc.value or ""))
            if ch in seen_hashes:
                continue
            seen_hashes.add(ch)
            curated_lines.append(_curated_line(doc))
            if len(curated_lines) >= max(1, int(top_k or 3)):
                break
    except Exception:
        logger.debug("second_brain: curated retrieval failed", exc_info=True)

    if not curated_lines:
        return []
    return [{"role": "system",
             "content": "=== Second Brain (AgentDB) ===\n" + "\n".join(curated_lines[: max(1, int(top_k or 3))])}]


async def _store_conversation_memory(agent_id, org_id, conversation_id, text, source) -> bool:
    ref = _trim(text, 400)
    if not ref:
        return False
    try:
        await upsert_curated_document(
            org_id=org_id,
            title=f"Conversa ({source})",
            content=ref,
            scope="agent",
            target_agent_id=agent_id,
            owner=str(agent_id),
            version="1",
            source=source,
            curator_id=str(agent_id),
            created_by_role="ingest",
        )
        return True
    except Exception:
        logger.debug("second_brain: conversation ingest failed", exc_info=True)
        return False


async def ingest_conversation(agent_id, org_id, conversation_id, text, source="transcript"):
    """Persist conversation text as a curated internal document (best-effort)."""
    return await _store_conversation_memory(agent_id, org_id, conversation_id, text, source)


async def consolidate_reflection(agent_id, org_id, conversation_id, reflections):
    """Persist reflections as a curated internal document (best-effort)."""
    ref = _trim(" | ".join(_trim(r, 200) for r in (reflections or []) if _trim(r, 200)), 400)
    return await _store_conversation_memory(agent_id, org_id, conversation_id, ref, "reflection")
