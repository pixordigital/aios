"""Workflow run leases: one worker owns a run, release makes it recoverable."""

import pytest

from aios.core.workflow import _acquire_run_lease, _release_run_lease
from aios.db.models import Workflow, WorkflowRun


@pytest.mark.asyncio
async def test_run_lease_is_exclusive_and_releasable(test_session, test_org):
    wf = Workflow(org_id=test_org.id, name="lease-wf")
    test_session.add(wf)
    await test_session.flush()
    run = WorkflowRun(
        id="lease-run", workflow_id=wf.id, org_id=test_org.id, inputs={"input": "x"}
    )
    test_session.add(run)
    await test_session.commit()

    assert await _acquire_run_lease(run.id, "worker-a", 60)
    assert not await _acquire_run_lease(run.id, "worker-b", 60)
    await _release_run_lease(run.id, "worker-a")
    assert await _acquire_run_lease(run.id, "worker-b", 60)
