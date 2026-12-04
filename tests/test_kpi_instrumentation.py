"""No-synthetic KPI instrumentation contract."""

import pytest

from aios.core.kpi_instrumentation import (
    KPIReading,
    NOT_INSTRUMENTED,
    clear_sources,
    record_approval_latency,
    record_mission_cost,
    record_mission_exception,
    record_mission_hours_saved,
    record_mission_outcome,
    record_reading,
    register_source,
)


@pytest.fixture(autouse=True)
def _clean_registry():
    clear_sources()
    yield
    clear_sources()


def test_missing_source_returns_not_instrumented():
    reading = record_reading(
        name="mrr",
        value=1200.0,
        unit="usd",
        source="billing_db",
    )
    assert isinstance(reading, KPIReading)
    assert reading.instrumented is False
    assert reading.status == NOT_INSTRUMENTED
    assert reading.value is None
    assert reading.source == "billing_db"


def test_numeric_reading_from_known_source_ok():
    register_source("billing_db", description="Billing DB", owner="finance")
    reading = record_reading(
        name="mrr",
        value=1200.5,
        unit="usd",
        source="billing_db",
        observed_at="2026-11-25T12:00:00+00:00",
        confidence=0.95,
    )
    assert reading.instrumented is True
    assert reading.status == "ok"
    assert reading.name == "mrr"
    assert reading.value == 1200.5
    assert reading.unit == "usd"
    assert reading.source == "billing_db"
    assert reading.observed_at == "2026-11-25T12:00:00+00:00"
    assert reading.confidence == 0.95


def test_synthetic_or_fabricated_flag_rejected():
    register_source("billing_db")
    with pytest.raises(ValueError, match="synthetic/fabricated"):
        record_reading(
            name="mrr",
            value=100.0,
            unit="usd",
            source="billing_db",
            synthetic=True,
        )
    with pytest.raises(ValueError, match="synthetic/fabricated"):
        record_reading(
            name="mrr",
            value=100.0,
            unit="usd",
            source="billing_db",
            fabricated=True,
        )


def test_unknown_as_number_rejected():
    register_source("billing_db")
    with pytest.raises(ValueError, match="unknown-as-number"):
        record_reading(name="mrr", value=None, unit="usd", source="billing_db")
    with pytest.raises(ValueError, match="unknown-as-number"):
        record_reading(name="mrr", value="unknown", unit="usd", source="billing_db")
    with pytest.raises(ValueError, match="unknown-as-number"):
        record_reading(name="mrr", value=float("nan"), unit="usd", source="billing_db")


def test_record_mission_outcome_success_ok():
    reading = record_mission_outcome(
        mission_id="mission-1",
        org_id="org-1",
        outcome="completed",
        success=1.0,
    )
    assert reading.instrumented is True
    assert reading.status == "ok"
    assert reading.source == "mission.outcomes"
    assert float(reading.value) == 1.0


def test_record_mission_outcome_success_not_derivable_not_instrumented():
    reading = record_mission_outcome(
        mission_id="mission-1",
        org_id="org-1",
        outcome="completed",
        success=None,
    )
    assert reading.instrumented is False
    assert reading.status == NOT_INSTRUMENTED
    assert reading.value is None
    assert reading.reason == "success_not_derivable"


def test_record_mission_cost_ok_and_unknown():
    ok_reading = record_mission_cost(mission_id="mission-1", org_id="org-1", cost_usd=1.25)
    assert ok_reading.instrumented is True
    assert float(ok_reading.value) == 1.25
    assert ok_reading.source == "mission.costs"
    unknown = record_mission_cost(mission_id="mission-1", org_id="org-1", cost_usd=None)
    assert unknown.instrumented is False
    assert unknown.status == NOT_INSTRUMENTED


def test_record_mission_exception_ok():
    reading = record_mission_exception(mission_id="mission-1", org_id="org-1", error="task:a failed")
    assert reading.instrumented is True
    assert float(reading.value) == 1.0
    assert reading.source == "mission.exceptions"


def test_record_approval_latency_ok_and_missing():
    ok = record_approval_latency(
        approval_id="approval-1",
        created_at="2026-12-01T10:00:00Z",
        decided_at="2026-12-01T11:30:00Z",
    )
    assert ok.instrumented is True
    assert abs(float(ok.value) - 1.5) < 1e-9
    assert ok.source == "governance.approval_latency"
    missing = record_approval_latency(
        approval_id="approval-1",
        created_at=None,
        decided_at="2026-12-01T11:30:00Z",
    )
    assert missing.instrumented is False
    assert missing.status == NOT_INSTRUMENTED
    assert missing.reason == "decision_timestamps_missing"


def test_record_mission_hours_saved_ok_and_missing():
    ok = record_mission_hours_saved(
        mission_id="mission-1",
        org_id="org-1",
        created_at="2026-12-01T10:00:00Z",
        completed_at="2026-12-01T11:30:00Z",
    )
    assert ok.instrumented is True
    assert ok.source == "mission.hours_saved"
    assert abs(float(ok.value) - 1.5) < 1e-9
    assert ok.unit == "hours"
    missing = record_mission_hours_saved(
        mission_id="mission-1",
        org_id="org-1",
        created_at=None,
        completed_at="2026-12-01T11:30:00Z",
    )
    assert missing.instrumented is False
    assert missing.status == NOT_INSTRUMENTED
    assert missing.reason == "mission_timestamps_missing"
