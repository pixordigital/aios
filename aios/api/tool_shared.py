"""Shared tool-execution helpers for the MCP and tools endpoints."""

from typing import Any

from sqlalchemy import select

from aios.db.backend import DatabaseBackend
from aios.db.models import Organization
from aios.governance.ocp import DepartmentMember


def approval_tool_args_match(*, tool_name: str, args: dict[str, Any], tool_args: Any) -> bool:
    """Accept exact args or common wrapper shapes; reject mismatched explicit fields."""
    if not isinstance(tool_args, dict):
        return False
    expected_name = str(tool_name or "")
    if "tool_name" in tool_args and str(tool_args.get("tool_name") or "") != expected_name:
        return False
    candidates = [tool_args]
    for k in ("args", "arguments", "payload", "input"):
        v = tool_args.get(k)
        if isinstance(v, dict):
            candidates.append(v)
    for cand in candidates:
        if cand == args:
            return True
        # Subset match when args are explicit; extra metadata keys allowed.
        if args and all(k in cand and cand.get(k) == v for k, v in args.items()):
            # Avoid matching obvious wrappers with different nested payload.
            if "args" in cand or "arguments" in cand or "payload" in cand or "input" in cand:
                continue
            return True
    return False


async def tool_actor_context(db: DatabaseBackend, user) -> dict:
    """Best-effort actor identity for tool execution. Fail closed downstream if unresolved."""
    actor_departments: set[str] = set()
    is_founder = False
    try:
        rows = (
            await db.execute(
                select(DepartmentMember.department_id).where(
                    DepartmentMember.org_id == user.org_id,
                    DepartmentMember.user_id == user.id,
                )
            )
        ).scalars().all()
        actor_departments = {d for d in rows if d}
        org = await db.get(Organization, user.org_id)
        extra = (org.extra_data or {}) if org else {}
        is_founder = bool(extra.get("founder_user_id") == user.id or getattr(user, "role", "") == "owner")
    except Exception:
        pass
    granted_record_ids: set[str] = set()
    try:
        from aios.tools.rag_search import resolve_granted_record_ids

        granted_record_ids = await resolve_granted_record_ids(
            str(getattr(user, "org_id", "") or ""),
            str(getattr(user, "id", "") or ""),
            db=db,
        )
    except Exception:
        granted_record_ids = set()
    return {
        "actor_user_id": str(getattr(user, "id", "") or ""),
        "actor_departments": actor_departments,
        "is_founder": is_founder,
        "granted_record_ids": granted_record_ids,
    }
