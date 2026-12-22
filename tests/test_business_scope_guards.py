"""Integration-style scope guards: fail-closed/no-fake-integration scaffolds."""

import pytest

from aios.core.business_execution import ExecutionDenied, ExecutionRegistry
from aios.core.kpi_instrumentation import NOT_INSTRUMENTED, clear_sources, record_reading


@pytest.fixture(autouse=True)
def _clean_kpi_sources():
    clear_sources()
    yield
    clear_sources()


async def test_execution_registry_no_adapter_denies():
    registry = ExecutionRegistry(idempotency_store=None, require_durable_idempotency=False)

    with pytest.raises(ExecutionDenied, match="not configured"):
        await registry.execute(
            adapter="missing_adapter",
            action="invoice.create",
            payload={"customer": "acme", "org_id": "org1"},
            idempotency_key="idem-scope-1",
        )


async def test_kpi_instrumentation_record_reading_unknown_source_not_instrumented():
    reading = record_reading(
        name="mrr",
        value=1200.0,
        unit="usd",
        source="unknown_billing_db",
    )

    assert reading.instrumented is False
    assert reading.status == NOT_INSTRUMENTED
    assert reading.value is None
    assert reading.source == "unknown_billing_db"
