"""ARVO-absorbed models registered on AIOS `Base` (tables in `aios` schema).

Restores `aios.governance.arvo` absorbed tables removed in this session.
Migration `q1r2s3t4u5v6_arvo_absorbed_models` created the matching schema.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from aios.db.models import Base, OrgScopedMixin, TimestampMixin, _uuid

from sqlalchemy import JSON as SA_JSON

# Findings lifecycle — Spec §164 DETECTED→...→FINANCIALLY_VERIFIED
FINDING_STATUSES = [
    "DETECTED", "TRIAGED", "VALIDATING", "VALIDATED", "ACTION_PLANNED",
    "ACTION_APPROVED", "ACTION_EXECUTED", "RESOLVED", "FINANCIALLY_VERIFIED", "REJECTED",
]

FINDING_KINDS = ["LEAKAGE", "PRICING", "DISCOUNT", "COMMITMENT"]


class Finding(Base, TimestampMixin, OrgScopedMixin):
    __tablename__ = "findings"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    kind: Mapped[str] = mapped_column(String(100), index=True)
    status: Mapped[str] = mapped_column(String(30), default="DETECTED")
    severity: Mapped[str] = mapped_column(String(20), default="MEDIUM")  # LOW|MEDIUM|HIGH|CRITICAL
    title: Mapped[str] = mapped_column(String(500))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    exposure_amount: Mapped[str] = mapped_column(String(50), default="0")  # Decimal string, never float
    currency: Mapped[str] = mapped_column(String(3), default="BRL")
    confidence: Mapped[str] = mapped_column(String(20), default="MEDIUM")
    evidence_pack: Mapped[dict] = mapped_column(SA_JSON, default=dict)
    provenance: Mapped[dict] = mapped_column(SA_JSON, default=dict)
    idempotency_key: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    __table_args__ = (Index("ix_findings_org_severity", "org_id", "severity"),)
    evidences = relationship("FindingEvidence", back_populates="finding", cascade="all, delete-orphan")


class FindingEvidence(Base, TimestampMixin):
    __tablename__ = "finding_evidences"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    finding_id: Mapped[str] = mapped_column(ForeignKey("findings.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(50))  # SOURCE|CALCULATION|EVIDENCE
    content: Mapped[dict] = mapped_column(SA_JSON, default=dict)
    finding = relationship("Finding", back_populates="evidences")


class Action(Base, TimestampMixin, OrgScopedMixin):
    __tablename__ = "actions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    finding_id: Mapped[str] = mapped_column(ForeignKey("findings.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(30), default="PROPOSED")  # PROPOSED→PENDING_APPROVAL→APPROVED→EXECUTED→VERIFIED / REJECTED
    approved_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    executed_at: Mapped[datetime | None] = mapped_column(nullable=True)
    verified_amount: Mapped[str | None] = mapped_column(String(50), nullable=True)
    finding = relationship("Finding")


class FinancialEvent(Base, TimestampMixin, OrgScopedMixin):
    __tablename__ = "financial_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    kind: Mapped[str] = mapped_column(String(50))  # REVENUE|DISCOUNT|RISK_EXPOSURE|RECOVERED
    amount: Mapped[str] = mapped_column(String(50), default="0")
    currency: Mapped[str] = mapped_column(String(3), default="BRL")
    idempotency_key: Mapped[str] = mapped_column(String(100), index=True)
    attribution_level: Mapped[int] = mapped_column(default=0)  # 0-4 spec
    confidence: Mapped[str | None] = mapped_column(String(20), nullable=True)
    provenance: Mapped[dict] = mapped_column(SA_JSON, default=dict)
    __table_args__ = (Index("ix_financial_events_org_idem", "org_id", "idempotency_key", unique=True),)


class FinancialLedger(Base, TimestampMixin, OrgScopedMixin):
    __tablename__ = "financial_ledger"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    event_id: Mapped[str | None] = mapped_column(ForeignKey("financial_events.id", ondelete="SET NULL"), nullable=True)
    entry_type: Mapped[str] = mapped_column(String(30))  # DEBIT|CREDIT|VERIFIED
    amount: Mapped[str] = mapped_column(String(50), default="0")
    currency: Mapped[str] = mapped_column(String(3), default="BRL")
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    __table_args__ = (
        Index("ix_financial_ledger_event_id", "event_id"),
        Index("ix_financial_ledger_org_entry_type", "org_id", "entry_type"),
    )
