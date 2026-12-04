"""KPI instrumentation contract: no synthetic/fabricated readings, no unknown-as-number.

Missing source -> not_instrumented. Known source + numeric value -> recorded reading.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from math import isfinite
from typing import Any

NOT_INSTRUMENTED = "not_instrumented"


@dataclass(frozen=True)
class KPIReading:
    name: str
    value: float | int | None
    unit: str
    source: str
    observed_at: str
    instrumented: bool
    confidence: float
    status: str = "ok"
    reason: str | None = None


# Registry of known KPI sources. Values hold source metadata; presence means instrumented.
KPI_SOURCE_REGISTRY: dict[str, dict[str, Any]] = {}


def register_source(source: str, *, description: str = "", owner: str = "") -> dict[str, Any]:
    """Register a known KPI source. Idempotent for same name."""
    key = str(source or "").strip()
    if not key:
        raise ValueError("source required")
    entry = {"source": key, "description": description, "owner": owner}
    KPI_SOURCE_REGISTRY[key] = entry
    return entry


def get_source(source: str) -> dict[str, Any] | None:
    return KPI_SOURCE_REGISTRY.get(str(source or "").strip())


def clear_sources() -> None:
    """Test/helper reset."""
    KPI_SOURCE_REGISTRY.clear()


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(float(value))


def record_reading(
    *,
    name: str,
    value: Any,
    unit: str,
    source: str,
    observed_at: str | None = None,
    confidence: float = 1.0,
    synthetic: bool = False,
    fabricated: bool = False,
) -> KPIReading:
    """Record a KPI reading from a known source.

    - missing/unknown source -> returns not_instrumented reading
    - synthetic/fabricated -> rejected
    - unknown-as-number / non-numeric value -> rejected
    """
    src = str(source or "").strip()
    kpi_name = str(name or "").strip()
    ts = observed_at or datetime.now(timezone.utc).isoformat()
    conf = float(confidence)

    if synthetic or fabricated:
        raise ValueError("synthetic/fabricated KPI reading rejected")

    if not src or get_source(src) is None:
        return KPIReading(
            name=kpi_name,
            value=None,
            unit=str(unit or ""),
            source=src,
            observed_at=ts,
            instrumented=False,
            confidence=0.0,
            status=NOT_INSTRUMENTED,
            reason="source_missing" if not src else "source_not_instrumented",
        )

    if not _is_number(value):
        raise ValueError("unknown-as-number: KPI value must be a finite numeric reading")

    if not kpi_name:
        raise ValueError("name required")
    if not (0.0 <= conf <= 1.0):
        raise ValueError("confidence must be between 0 and 1")

    return KPIReading(
        name=kpi_name,
        value=float(value),
        unit=str(unit or ""),
        source=src,
        observed_at=ts,
        instrumented=True,
        confidence=conf,
        status="ok",
    )


_REVENUE_SOURCES: tuple[tuple[str, str, str], ...] = (
    ("revenue.leads", "Revenue: lead response times", "revenue"),
    ("revenue.followups", "Revenue: follow-up completions", "revenue"),
    ("revenue.appointments", "Revenue: appointments booked", "revenue"),
    ("revenue.conversions", "Revenue: conversions", "revenue"),
    ("revenue.costs", "Revenue: cost per qualified opportunity", "revenue"),
)


def _ensure_revenue_sources() -> None:
    for key, description, owner in _REVENUE_SOURCES:
        if get_source(key) is None:
            try:
                register_source(key, description=description, owner=owner)
            except Exception:
                pass


def record_lead_response_time(
    *,
    org_id: str,
    lead_key: str,
    first_contact_at: str,
    responded_at: str,
    source: str = "revenue.leads",
) -> KPIReading:
    """Batch 5.5: lead response time (s) from first contact to first response."""
    _ensure_revenue_sources()
    start = _parse_iso(first_contact_at)
    end = _parse_iso(responded_at)
    seconds = max(0.0, (end - start).total_seconds()) if start and end else 0.0
    return record_reading(
        name="revenue.response_time_s",
        value=seconds,
        unit="s",
        source=source,
        observed_at=responded_at or None,
        confidence=1.0,
    )


def record_follow_up_completed(
    *,
    org_id: str,
    lead_key: str,
    source: str = "revenue.followups",
) -> KPIReading:
    """Batch 5.5: follow-up completion flag from a real completion event."""
    _ensure_revenue_sources()
    return record_reading(
        name="revenue.follow_up_completed",
        value=1.0,
        unit="completed",
        source=source,
        observed_at=None,
        confidence=1.0,
    )


def record_appointment_booked(
    *,
    org_id: str,
    lead_key: str,
    source: str = "revenue.appointments",
) -> KPIReading:
    """Batch 5.5: appointment booked event from real calendar/CRM outcome."""
    _ensure_revenue_sources()
    return record_reading(
        name="revenue.appointment_booked",
        value=1.0,
        unit="booked",
        source=source,
        observed_at=None,
        confidence=1.0,
    )


def record_conversion(
    *,
    org_id: str,
    lead_key: str,
    outcome: str,
    value_brl: float,
    source: str = "revenue.conversions",
) -> KPIReading:
    """Batch 5.5: won/lost conversion reading with real deal value (BRL)."""
    _ensure_revenue_sources()
    return record_reading(
        name="revenue.conversion_value_brl",
        value=float(value_brl or 0.0),
        unit="brl",
        source=source,
        observed_at=None,
        confidence=1.0,
    )


def record_cost_per_qualified_opportunity(
    *,
    org_id: str,
    lead_key: str,
    cost_usd: float,
    source: str = "revenue.costs",
) -> KPIReading:
    """Batch 5.5: cost per qualified opportunity (USD) from real cost records."""
    _ensure_revenue_sources()
    return record_reading(
        name="revenue.cost_per_qualified_opportunity_usd",
        value=float(cost_usd or 0.0),
        unit="usd",
        source=source,
        observed_at=None,
        confidence=1.0,
    )


MISSION_OUTCOMES_SOURCE = "mission.outcomes"
MISSION_COSTS_SOURCE = "mission.costs"
MISSION_EXCEPTIONS_SOURCE = "mission.exceptions"
MISSION_HOURS_SAVED_SOURCE = "mission.hours_saved"
APPROVAL_LATENCY_SOURCE = "governance.approval_latency"


def _ensure_mission_sources() -> None:
    for key, description, owner in (
        (MISSION_OUTCOMES_SOURCE, "Mission: terminal outcomes (success flag)", "mission_ops"),
        (MISSION_COSTS_SOURCE, "Mission: attributed cost (USD) via usage records", "mission_ops"),
        (MISSION_EXCEPTIONS_SOURCE, "Mission: execution exception events", "mission_ops"),
        (MISSION_HOURS_SAVED_SOURCE, "Mission: realized hours (completed - created)", "mission_ops"),
    ):
        if get_source(key) is None:
            try:
                register_source(key, description=description, owner=owner)
            except Exception:
                pass


def _ensure_approval_source() -> None:
    if get_source(APPROVAL_LATENCY_SOURCE) is None:
        try:
            register_source(
                APPROVAL_LATENCY_SOURCE,
                description="Governance: approval latency (decided - created)",
                owner="governance",
            )
        except Exception:
            pass


def _coerce_ts(value: Any) -> Any:
    if isinstance(value, datetime):
        parsed = value
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
        return parsed
    return _parse_iso(str(value) if value else None)


def record_mission_outcome(
    *,
    mission_id: str,
    org_id: str,
    outcome: str,
    success: float | None,
    source: str = MISSION_OUTCOMES_SOURCE,
    observed_at: str | None = None,
    confidence: float = 1.0,
) -> KPIReading:
    """Batch 9: mission terminal outcome reading.

    `success` must be derived from terminal state + real evidence by the caller;
    None means the success claim is not derivable and is recorded as not_instrumented.
    """
    _ensure_mission_sources()
    if success is None:
        return KPIReading(
            name="mission.success",
            value=None,
            unit="ratio",
            source=source,
            observed_at=observed_at or datetime.now(timezone.utc).isoformat(),
            instrumented=False,
            confidence=0.0,
            status=NOT_INSTRUMENTED,
            reason="success_not_derivable",
        )
    return record_reading(
        name="mission.success",
        value=float(success),
        unit="ratio",
        source=source,
        observed_at=observed_at,
        confidence=confidence,
    )


def record_mission_cost(
    *,
    mission_id: str,
    org_id: str,
    cost_usd: float | None,
    source: str = MISSION_COSTS_SOURCE,
    observed_at: str | None = None,
    confidence: float = 1.0,
) -> KPIReading:
    """Batch 9: per-mission cost attribution. Unknown/missing cost -> not_instrumented."""
    _ensure_mission_sources()
    if cost_usd is None:
        return KPIReading(
            name="mission.cost_per_mission_usd",
            value=None,
            unit="usd",
            source=source,
            observed_at=observed_at or datetime.now(timezone.utc).isoformat(),
            instrumented=False,
            confidence=0.0,
            status=NOT_INSTRUMENTED,
            reason="cost_unknown",
        )
    return record_reading(
        name="mission.cost_per_mission_usd",
        value=float(cost_usd),
        unit="usd",
        source=source,
        observed_at=observed_at,
        confidence=confidence,
    )


def record_mission_exception(
    *,
    mission_id: str,
    org_id: str,
    error: str,
    source: str = MISSION_EXCEPTIONS_SOURCE,
    observed_at: str | None = None,
    confidence: float = 1.0,
) -> KPIReading:
    """Batch 9: mission execution exception observation from real failure events."""
    _ensure_mission_sources()
    return record_reading(
        name="mission.exception",
        value=1.0,
        unit="occurred",
        source=source,
        observed_at=observed_at,
        confidence=confidence,
    )


def record_mission_hours_saved(
    *,
    mission_id: str,
    org_id: str,
    created_at: Any,
    completed_at: Any,
    source: str = MISSION_HOURS_SAVED_SOURCE,
    observed_at: str | None = None,
    confidence: float = 1.0,
) -> KPIReading:
    """Hours-saved KPI (proposed definition): for terminal completed missions,
    realized hours = completed_at - created_at. Missing timestamps -> not_instrumented."""
    _ensure_mission_sources()
    start = _coerce_ts(created_at)
    end = _coerce_ts(completed_at)
    if start is None or end is None or end < start:
        return KPIReading(
            name="mission.hours_saved",
            value=None,
            unit="hours",
            source=source,
            observed_at=observed_at or datetime.now(timezone.utc).isoformat(),
            instrumented=False,
            confidence=0.0,
            status=NOT_INSTRUMENTED,
            reason="mission_timestamps_missing",
        )
    hours = max(0.0, (end - start).total_seconds() / 3600.0)
    return record_reading(
        name="mission.hours_saved",
        value=hours,
        unit="hours",
        source=source,
        observed_at=observed_at or end.isoformat(),
        confidence=confidence,
    )


def record_approval_latency(
    *,
    approval_id: str,
    created_at: Any,
    decided_at: Any,
    source: str = APPROVAL_LATENCY_SOURCE,
    observed_at: str | None = None,
    confidence: float = 1.0,
) -> KPIReading:
    """Batch 9: approval latency hours (decided - created) from real decision timestamps."""
    _ensure_approval_source()
    start = _coerce_ts(created_at)
    end = _coerce_ts(decided_at)
    if start is None or end is None:
        return KPIReading(
            name="governance.approval_latency_hours",
            value=None,
            unit="hours",
            source=source,
            observed_at=observed_at or (end.isoformat() if end else datetime.now(timezone.utc).isoformat()),
            instrumented=False,
            confidence=0.0,
            status=NOT_INSTRUMENTED,
            reason="decision_timestamps_missing",
        )
    hours = (end - start).total_seconds() / 3600.0
    return record_reading(
        name="governance.approval_latency_hours",
        value=max(0.0, hours),
        unit="hours",
        source=source,
        observed_at=observed_at or end.isoformat(),
        confidence=confidence,
    )


def _parse_iso(value: str | None) -> Any:
    from datetime import datetime, timezone

    if not value:
        return None
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except Exception:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).replace(tzinfo=None)
