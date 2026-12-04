"""Batch 5.5: revenue KPI emission from real readings (no synthetic values)."""

from __future__ import annotations

import pytest

from aios.core.kpi_instrumentation import (
    NOT_INSTRUMENTED,
    clear_sources,
    record_appointment_booked,
    record_conversion,
    record_cost_per_qualified_opportunity,
    record_follow_up_completed,
    record_lead_response_time,
)


@pytest.fixture(autouse=True)
def _clean_kpi_sources():
    clear_sources()
    yield
    clear_sources()


def test_record_lead_response_time_ok():
    reading = record_lead_response_time(
        org_id="org-1",
        lead_key="lead-1",
        first_contact_at="2026-12-01T10:00:00Z",
        responded_at="2026-12-01T10:05:00Z",
    )
    assert reading.instrumented is True
    assert reading.status == "ok"
    assert reading.source == "revenue.leads"
    assert float(reading.value) == 300.0


def test_record_lead_response_time_unknown_source_not_instrumented():
    reading = record_lead_response_time(
        org_id="org-1",
        lead_key="lead-1",
        first_contact_at="2026-12-01T10:00:00Z",
        responded_at="2026-12-01T10:05:00Z",
        source="unknown.source",
    )
    assert reading.instrumented is False
    assert reading.status == NOT_INSTRUMENTED
    assert reading.value is None


def test_record_follow_up_completed_ok():
    reading = record_follow_up_completed(org_id="org-1", lead_key="lead-1")
    assert reading.instrumented is True
    assert reading.status == "ok"


def test_record_appointment_booked_ok():
    reading = record_appointment_booked(org_id="org-1", lead_key="lead-1")
    assert reading.instrumented is True
    assert reading.status == "ok"


def test_record_conversion_ok():
    reading = record_conversion(org_id="org-1", lead_key="lead-1", outcome="won", value_brl=12500.0)
    assert reading.instrumented is True
    assert reading.status == "ok"
    assert float(reading.value) == 12500.0


def test_record_cost_per_qualified_opportunity_ok():
    reading = record_cost_per_qualified_opportunity(org_id="org-1", lead_key="lead-1", cost_usd=3.5)
    assert reading.instrumented is True
    assert reading.status == "ok"
    assert float(reading.value) == 3.5
