"""API for founder-coordinated business runs."""

from fastapi import APIRouter, Depends, HTTPException

from aios.api.deps import get_current_user, get_org_id, verify_org_access_async
from aios.core.business_run import (
    BusinessRunSpec,
    advance_business_run,
    create_business_run,
    run_business_run,
)
from aios.db.backend import DatabaseBackend, get_db_backend
from aios.db.models import Organization
from aios.governance.ocp import DecisionRecord, SharedTask

router = APIRouter(prefix="/api/business-runs", tags=["business-runs"])


@router.post("")
async def create_run(
    body: BusinessRunSpec,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    org = await db.get(Organization, org_id)
    if org is None or org.slug != body.org_slug:
        raise HTTPException(403, "org_slug does not match authenticated organization")
    try:
        result = await create_business_run(db, body, user.id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    await db.commit()
    return result


@router.post("/{run_task_id}/advance")
async def advance_run(
    run_task_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    task = await db.get(SharedTask, run_task_id)
    await verify_org_access_async(
        org_id, task, db=db, actor_id=user.id, source="api.business_runs.advance"
    )
    result = await advance_business_run(db, run_task_id, user.id)
    await db.commit()
    return result


@router.post("/{run_task_id}/run")
async def run_run(
    run_task_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    task = await db.get(SharedTask, run_task_id)
    await verify_org_access_async(
        org_id, task, db=db, actor_id=user.id, source="api.business_runs.run"
    )
    result = await run_business_run(db, run_task_id, user.id)
    await db.commit()
    return result


@router.get("/{run_task_id}")
async def get_run(
    run_task_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    task = await db.get(SharedTask, run_task_id)
    await verify_org_access_async(
        org_id, task, db=db, actor_id=user.id, source="api.business_runs.get"
    )
    run = (task.inputs or {}).get("business_run") or {}
    decision = None
    if run.get("decision_id"):
        decision = await db.get(DecisionRecord, str(run["decision_id"]))
        if decision is not None and decision.org_id != task.org_id:
            decision = None
    return {
        "status": task.status,
        "decision_status": decision.status if decision else None,
        "step_states": run.get("step_states") or [],
        "receipts": run.get("receipts") or [],
        "plan_hash": run.get("plan_hash"),
    }
