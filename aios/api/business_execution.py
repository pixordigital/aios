"""Controlled internal API for fail-closed business execution.

Caller boundary: org owner/founder may execute an approved adapter directly.
Any other org member must present an approved PendingAction bound to the exact
action, named ``business_execution.<adapter>.<action>`` with ``tool_args`` equal
to the request payload. Approval evidence is consumed atomically on use.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from aios.api.deps import get_current_user, get_org_id
from aios.config import settings
from aios.core.approval_evidence import verify_and_consume_approval
from aios.core.business_execution import ExecutionDenied
from aios.core.business_execution_service import (
    execute_controlled_business_action,
    is_business_idempotency_durable,
)
from aios.db.backend import DatabaseBackend, get_db_backend
from aios.db.models import Organization
from aios.governance.security import is_founder_authority

router = APIRouter(prefix="/api/internal/business-execution", tags=["business-execution"])


class BusinessExecutionRequest(BaseModel):
    adapter: str = Field(..., min_length=1)
    action: str = Field(..., min_length=1)
    payload: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = None
    side_effect: bool = True
    approval_action_id: str | None = None


def _approval_args_match(tool_args: Any, expected: dict[str, Any]) -> bool:
    return isinstance(tool_args, dict) and tool_args == expected


@router.post("/execute")
async def execute_business_action(
    body: BusinessExecutionRequest,
    request: Request,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    """Execute a business action through controlled fail-closed registry.

    Approval/config comes from server settings; caller cannot self-approve.
    Non-founder callers must present a consumed approval action bound to the
    exact adapter/action and payload.
    """

    payload = dict(body.payload or {})
    payload.setdefault("org_id", org_id)
    payload_org = str(payload.get("org_id") or "").strip()
    if payload_org != str(org_id):
        raise HTTPException(status_code=403, detail="payload.org_id must match authenticated org")

    org = await db.get(Organization, org_id)
    if not is_founder_authority(user=user, org=org):
        approval = await verify_and_consume_approval(
            db,
            org_id=str(org_id),
            approval_action_id=body.approval_action_id,
            expected_tool_name=f"business_execution.{body.adapter}.{body.action}",
            args_match=lambda tool_args: _approval_args_match(tool_args, dict(body.payload or {})),
        )
        if not approval.ok:
            await db.rollback()
            raise HTTPException(status_code=403, detail=f"approval required: {approval.reason}")

    audit_events: list[dict[str, Any]] = []

    def audit_callback(event: dict[str, Any]) -> None:
        item = dict(event)
        item.setdefault("org_id", org_id)
        audit_events.append(item)

    store = getattr(request.app.state, "business_idempotency_store", None)
    try:
        result = await execute_controlled_business_action(
            adapter=body.adapter,
            action=body.action,
            payload=payload,
            idempotency_key=body.idempotency_key,
            side_effect=body.side_effect,
            settings=settings,
            db=db,
            audit_callback=audit_callback,
            idempotency_store=store,
        )
    except ExecutionDenied as exc:
        await db.rollback()
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    await db.commit()

    return {
        "ok": result.ok,
        "adapter": result.adapter,
        "action": result.action,
        "idempotency_key": result.idempotency_key,
        "status": result.status,
        "detail": result.detail,
        "data": result.data,
        "audit": audit_events,
        "idempotency_durable": is_business_idempotency_durable(store),
    }
