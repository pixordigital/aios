"""Smoke test for business_context.build (read-only aggregator)."""
import pytest

from aios.core.business_context import build


@pytest.mark.asyncio
async def test_business_context_build_smoke_empty_org(test_org):
    payload = await build(test_org.id, "smoke purpose")
    assert payload.get("ok") is True
    assert payload.get("org_id") == test_org.id
    assert "sections" in payload
    sections = payload["sections"]
    # required keys present
    for k in ("identity", "departments", "objectives", "customers", "open_tasks", "recent_decisions", "knowledge_hits"):
        assert k in sections, f"missing section {k}"
        assert "provenance" in sections[k]
    # identity should have data
    assert sections["identity"]["data"] is not None
