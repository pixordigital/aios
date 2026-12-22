import uuid
from datetime import datetime, timezone

from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Float, Index, Integer, Numeric, String, Table, Text, UniqueConstraint, text
from sqlalchemy import JSON
from sqlalchemy.orm import Mapped, mapped_column, relationship

from aios.db.engine import Base


def _uuid():
    return str(uuid.uuid4())


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


# --- Mixins ---

class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(default=_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(default=_now, onupdate=_now)


class OrgScopedMixin:
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)


# --- Organization ---

class Organization(Base, TimestampMixin):
    __tablename__ = "organizations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(255))
    slug: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    is_active: Mapped[bool] = mapped_column(default=True)
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)
    # White-label: remove "Powered by AIOS" branding, custom domain support
    white_label: Mapped[bool] = mapped_column(default=False)
    custom_domain: Mapped[str | None] = mapped_column(String(255), nullable=True, unique=True)
    # Tamper/license tracking (Control Plane)
    tamper_score: Mapped[int] = mapped_column(default=0)
    license_status: Mapped[str] = mapped_column(String(20), default="active")
    suspended_at: Mapped[datetime | None] = mapped_column(nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(nullable=True)

    users = relationship("User", back_populates="organization")
    agents = relationship("Agent", back_populates="organization")
    teams = relationship("Team", back_populates="organization")
    channels = relationship("ChannelConnection", back_populates="organization")


# Pixor owner org always holds the unlimited plan. One choke point — every ORM
# write (register, billing upgrade/downgrade, admin edits) flows through flush,
# so a before_flush hook beats guarding each call site.
_PIXOR_SLUG = "pixor"


def is_pixor_slug(slug: str | None) -> bool:
    return slug == _PIXOR_SLUG


def _pixor_is_unlimited(org: "Organization") -> None:
    if org.slug != _PIXOR_SLUG:
        return
    data = org.extra_data if isinstance(org.extra_data, dict) else {}
    if data.get("plan") != "unlimited":
        data["plan"] = "unlimited"
        data["unlimited"] = True
        org.extra_data = data


from sqlalchemy import event  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

@event.listens_for(Session, "before_flush")
def _org_before_flush(session, context, instances):
    for org in session.new:
        if isinstance(org, Organization):
            _pixor_is_unlimited(org)
    for org in session.dirty:
        if isinstance(org, Organization):
            _pixor_is_unlimited(org)


# --- User ---

class User(Base, TimestampMixin):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    hashed_password: Mapped[str] = mapped_column(String(255))
    api_key_hash: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"))
    role: Mapped[str] = mapped_column(String(50), default="admin")
    email_verified: Mapped[bool] = mapped_column(default=False)
    totp_secret: Mapped[str | None] = mapped_column(String(64), nullable=True)
    totp_enabled: Mapped[bool] = mapped_column(default=False)
    totp_backup_codes: Mapped[list | None] = mapped_column(JSON, nullable=True, default=None)

    organization = relationship("Organization", back_populates="users")
    memberships = relationship("OrganizationMembership", back_populates="user", cascade="all, delete-orphan")


class OrganizationMembership(Base, TimestampMixin):
    __tablename__ = "organization_memberships"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(50), default="admin")
    # Per-seat model allowlist. Empty/NULL -> org plan governs.
    allowed_models: Mapped[list | None] = mapped_column(JSON, nullable=True, default=None)
    # Per-user server locale (pt/en/es). NULL -> org default_locale -> pt.
    locale: Mapped[str | None] = mapped_column(String(8), nullable=True, default=None)

    user = relationship("User", back_populates="memberships")
    organization = relationship("Organization")

    __table_args__ = (
        UniqueConstraint("user_id", "org_id", name="uq_org_membership_user_org"),
    )


# --- Agent ---

class Agent(Base, TimestampMixin, OrgScopedMixin):
    __tablename__ = "agents"
    # One name per org (DB backstop behind the app-layer 409/422 checks):
    # logs/approvals/channel attribution must identify exactly one agent.
    __table_args__ = (UniqueConstraint("org_id", "name", name="uq_agents_org_name"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(255))
    agent_type: Mapped[str] = mapped_column(String(50), default="custom")
    llm_config: Mapped[dict] = mapped_column(JSON, default=dict)
    system_prompt: Mapped[str] = mapped_column(Text, default="")
    tools: Mapped[list] = mapped_column(JSON, default=list)
    memory_config: Mapped[dict] = mapped_column(JSON, default=lambda: {
        "short_term": {"max_messages": 50},
        "long_term": {"enabled": True, "top_k": 5},
        "episodic": {"enabled": True, "summarize_after": 10},
    })
    governance_config: Mapped[dict] = mapped_column(JSON, default=dict)
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)  # project_path, custom config
    status: Mapped[str] = mapped_column(String(20), default="draft")
    # Escalation chain (multi-agent): NULL = root of its org/team. Team-level
    # manager_agent_id remains the routing singleton; this is per-agent.
    reports_to: Mapped[str | None] = mapped_column(ForeignKey("agents.id"), nullable=True, index=True)

    organization = relationship("Organization", back_populates="agents")
    instances = relationship("AgentInstance", back_populates="agent")
    memories = relationship("Memory", back_populates="agent")


class AgentInstance(Base, TimestampMixin):
    __tablename__ = "agent_instances"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"))
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="idle")
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)

    agent = relationship("Agent", back_populates="instances")


# --- Team ---

team_agents = Table(
    "team_agents",
    Base.metadata,
    Column("team_id", String(36), ForeignKey("teams.id"), primary_key=True),
    Column("agent_id", String(36), ForeignKey("agents.id"), primary_key=True),
    Column("priority", Integer, default=0),
)


class Team(Base, TimestampMixin, OrgScopedMixin):
    __tablename__ = "teams"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(255))
    routing_strategy: Mapped[str] = mapped_column(String(50), default="supervisor")
    orchestrator_agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id"), nullable=True)
    manager_agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id"), nullable=True)
    handoff_config: Mapped[dict] = mapped_column(JSON, default=dict)  # {enabled: bool, manager_handles: list[str], auto_escalate: bool}
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)

    organization = relationship("Organization", back_populates="teams")
    agents = relationship("Agent", secondary=team_agents, lazy="selectin")
    orchestrator_agent = relationship("Agent", foreign_keys=[orchestrator_agent_id])
    manager_agent = relationship("Agent", foreign_keys=[manager_agent_id])


# --- Conversation ---

class Conversation(Base, TimestampMixin, OrgScopedMixin):
    __tablename__ = "conversations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    channel_connection_id: Mapped[str | None] = mapped_column(ForeignKey("channel_connections.id"), nullable=True)
    team_id: Mapped[str | None] = mapped_column(ForeignKey("teams.id"), nullable=True)
    agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id"), nullable=True)
    channel: Mapped[str] = mapped_column(String(50), default="web")
    # The contact on the other end (WhatsApp number, Slack user, ...). One
    # channel serves many contacts, so the thread is keyed by this, not by the
    # channel. The unique index is what stops two workers racing to create the
    # same contact's thread.
    external_id: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)

    messages = relationship("Message", back_populates="conversation", order_by="Message.created_at")

    __table_args__ = (
        UniqueConstraint(
            "org_id", "channel", "channel_connection_id", "external_id",
            name="uq_conversations_org_channel_contact",
        ),
    )


class Message(Base, TimestampMixin):
    __tablename__ = "messages"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    role: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text, default="")
    agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id"), nullable=True)
    tool_calls: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    tool_results: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    channel_message_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)

    conversation = relationship("Conversation", back_populates="messages")

    # Provider redeliveries (Slack retries, Evolution redelivery) must not
    # duplicate rows. NULLs never conflict in Postgres, so pre-existing rows
    # without an id are unaffected.
    __table_args__ = (
        UniqueConstraint("org_id", "channel_message_id", name="uq_messages_org_provider_msg"),
    )


# --- WhatsApp Cloud API: WABA connections + message templates ---
#
# Templates are assets of a WhatsApp Business Account, NOT of this app. They do
# not transfer between WABAs, so waba_id is denormalised onto the template row:
# every template query must scope to the org's own connection rather than
# trusting "the" default WABA.

class WhatsappConnection(Base, TimestampMixin, OrgScopedMixin):
    """One row per tenant's WhatsApp Business Account.

    Onboarding is deliberately manual: the tenant generates a system-user token
    with whatsapp_business_management for their own WABA and pastes it here.
    That avoids requiring us to be a Meta Tech Provider (which would require
    Advanced access and an App Review that can be rejected and restarted).
    """
    __tablename__ = "whatsapp_connections"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    waba_id: Mapped[str] = mapped_column(String(64), index=True)
    phone_number_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    business_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    display_name: Mapped[str] = mapped_column(String(255), default="")
    # encrypted via aios.core.secrets.encrypt_secret, never plaintext
    access_token_enc: Mapped[str] = mapped_column(Text, default="")
    # encrypted per-connection secret Meta echoes back on template webhooks, so
    # one tenant cannot flip another tenant's template status
    webhook_secret_enc: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(30), default="unverified")
    last_verified_at: Mapped[datetime | None] = mapped_column(nullable=True)

    __table_args__ = (
        UniqueConstraint("org_id", "waba_id", name="uq_whatsapp_conn_org_waba"),
    )


# Mirrors Meta's template status enum. PAUSED / DISABLED / LIMIT_EXCEEDED are
# not rejections: they mean a previously APPROVED template stopped being
# sendable, which silently breaks any automation still referencing it by name.
TEMPLATE_STATUSES = (
    "APPROVED", "PENDING", "REJECTED", "PAUSED", "DISABLED",
    "LIMIT_EXCEEDED", "IN_APPEAL", "PENDING_DELETION", "DELETED",
)

# Meta's rejected_reason enum is closed and coarse. Duplication — one of the
# most common causes — is NOT in it, and NONE is a valid value. We store exactly
# what Meta returns and never synthesise an explanation.
TEMPLATE_REJECT_REASONS = (
    "ABUSIVE_CONTENT", "INVALID_FORMAT", "NONE",
    "PROMOTIONAL", "TAG_CONTENT_MISMATCH", "SCAM",
)

TEMPLATE_CATEGORIES = ("UTILITY", "MARKETING", "AUTHENTICATION")

# Statuses whose template can actually be sent.
TEMPLATE_SENDABLE_STATUSES = ("APPROVED",)


class WhatsappTemplate(Base, TimestampMixin, OrgScopedMixin):
    """A message template authored here and tracked against Meta's copy."""
    __tablename__ = "whatsapp_templates"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    connection_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("whatsapp_connections.id"), index=True, nullable=True
    )
    waba_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    # Meta's numeric template id, assigned on submit.
    meta_template_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(255))
    language: Mapped[str] = mapped_column(String(16), default="pt_BR")
    category: Mapped[str] = mapped_column(String(30), default="UTILITY")
    sub_category: Mapped[str | None] = mapped_column(String(80), nullable=True)

    header_text: Mapped[str] = mapped_column(Text, default="")
    body: Mapped[str] = mapped_column(Text, default="")
    footer: Mapped[str] = mapped_column(Text, default="")
    # {"1": "João"} — Meta requires an example value per parameter at creation.
    examples_json: Mapped[dict] = mapped_column(JSON, default=dict)

    status: Mapped[str] = mapped_column(String(30), default="DRAFT", index=True)
    rejected_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    rejection_note: Mapped[str] = mapped_column(Text, default="")
    quality_score: Mapped[str | None] = mapped_column(String(30), nullable=True)
    message_send_ttl_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)

    submitted_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(nullable=True)
    # tracks the 10-edits-per-30-days quota Meta enforces on APPROVED templates
    edit_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_edit_at: Mapped[datetime | None] = mapped_column(nullable=True)
    local_notes: Mapped[str] = mapped_column(Text, default="")

    __table_args__ = (
        Index("ix_whatsapp_templates_org_status", "org_id", "status"),
        Index("ix_whatsapp_templates_org_name", "org_id", "name"),
        UniqueConstraint(
            "org_id", "waba_id", "name", "language", name="uq_watpl_org_waba_name_lang"
        ),
    )



# --- Channel Connection ---

class ChannelConnection(Base, TimestampMixin, OrgScopedMixin):
    __tablename__ = "channel_connections"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    channel_type: Mapped[str] = mapped_column(String(50))
    label: Mapped[str | None] = mapped_column(String(255), nullable=True, default="")
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    is_active: Mapped[bool] = mapped_column(default=True)
    agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id"), nullable=True)
    team_id: Mapped[str | None] = mapped_column(ForeignKey("teams.id"), nullable=True)

    organization = relationship("Organization", back_populates="channels")


# --- Tool ---

class Tool(Base, TimestampMixin, OrgScopedMixin):
    __tablename__ = "tools"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(255), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    input_schema: Mapped[dict] = mapped_column(JSON, default=dict)
    output_schema: Mapped[dict] = mapped_column(JSON, default=dict)
    code_reference: Mapped[str] = mapped_column(String(255), default="")
    is_builtin: Mapped[bool] = mapped_column(default=False)
    status: Mapped[str] = mapped_column(String(20), default="active")


# --- Invitation ---

class Artifact(Base, TimestampMixin):
    __tablename__ = "artifacts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    conversation_id: Mapped[str | None] = mapped_column(ForeignKey("conversations.id"), index=True, nullable=True)
    agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id"), nullable=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    filename: Mapped[str] = mapped_column(String(500))
    content_type: Mapped[str] = mapped_column(String(100), default="application/octet-stream")
    size_bytes: Mapped[int] = mapped_column(default=0)
    storage_path: Mapped[str] = mapped_column(String(1000))
    description: Mapped[str] = mapped_column(Text, default="")
    searchable_content: Mapped[str] = mapped_column(Text, default="")


class UsageRecord(Base):
    __tablename__ = "usage_records"
    __table_args__ = (UniqueConstraint("org_id", "date", name="uq_usage_records_org_date"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    date: Mapped[str] = mapped_column(String(10), index=True)  # YYYY-MM-DD
    # server_default matters: limits.py writes usage rows with raw SQL, which
    # bypasses SQLAlchemy's Python-side defaults and would hit NOT NULL.
    messages: Mapped[int] = mapped_column(default=0, server_default="0")
    llm_tokens: Mapped[int] = mapped_column(default=0, server_default="0")
    llm_calls: Mapped[int] = mapped_column(default=0, server_default="0")
    cost_usd: Mapped[float] = mapped_column(default=0.0, server_default="0")
    whatsapp_messages: Mapped[int] = mapped_column(default=0, server_default="0")
    whatsapp_cost_usd: Mapped[float] = mapped_column(default=0.0, server_default="0")
    whatsapp_split: Mapped[dict] = mapped_column(JSON, default=dict, server_default=text("'{}'"))


class RemoteInstance(Base, TimestampMixin):
    __tablename__ = "remote_instances"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    base_url: Mapped[str] = mapped_column(String(500))
    api_key: Mapped[str] = mapped_column(String(500), default="")
    client_org_id: Mapped[str] = mapped_column(String(36), default="")
    is_active: Mapped[bool] = mapped_column(default=True)
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)


class AuditLog(Base, TimestampMixin):
    __tablename__ = "audit_logs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    action: Mapped[str] = mapped_column(String(50), index=True)
    resource_type: Mapped[str] = mapped_column(String(50))
    resource_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    ip_address: Mapped[str | None] = mapped_column(String(45), nullable=True)


class Invitation(Base, TimestampMixin):
    __tablename__ = "invitations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    email: Mapped[str] = mapped_column(String(255), index=True)
    role: Mapped[str] = mapped_column(String(50), default="member")
    token: Mapped[str] = mapped_column(String(255), unique=True, index=True, default=_uuid)
    accepted: Mapped[bool] = mapped_column(default=False)
    expires_at: Mapped[datetime] = mapped_column(nullable=True)

class Memory(Base, TimestampMixin):
    __tablename__ = "memories"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), index=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    type: Mapped[str] = mapped_column(String(50))
    content: Mapped[str] = mapped_column(Text, default="")
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)

    agent = relationship("Agent", back_populates="memories")


class AgentMetric(Base):
    """Per-agent performance metrics — aggregated hourly."""
    __tablename__ = "agent_metrics"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), index=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    hour: Mapped[str] = mapped_column(String(13), index=True)  # YYYY-MM-DD-HH
    messages: Mapped[int] = mapped_column(default=0)
    tokens: Mapped[int] = mapped_column(default=0)
    errors: Mapped[int] = mapped_column(default=0)
    avg_response_ms: Mapped[int] = mapped_column(default=0)
    tool_calls: Mapped[int] = mapped_column(default=0)
    # Sample count behind avg_response_ms. The writer used (avg + dur) / 2,
    # which is the mean only when there are exactly two samples, so the
    # reported latency drifted toward the most recent call. Without a counter
    # a correct weighted mean is not computable in SQL.
    samples: Mapped[int] = mapped_column(default=0, server_default="0")

    # One row per agent per hour. Without this, two concurrent spans both saw
    # "no row" and both inserted; every later read then hit MultipleResultsFound,
    # which the writer swallowed -- permanently and silently killing telemetry.
    __table_args__ = (
        UniqueConstraint("agent_id", "hour", name="uq_agent_metrics_agent_hour"),
    )


class PendingAction(Base, TimestampMixin):
    """Human-in-the-loop approval queue for agent tool calls.

    This table is the canonical `approval_requests` store for the Batch 4
    unified governance contract: org-scoped approval carrying requester, mission
    linkage, action type/operation, context, risk, action fingerprint, requested
    permissions, budget impact, expiry, authority and evidence. `status` holds the
    decision (pending|approved|rejected|expired|consumed); decided_by/decided_at
    carry the human provenance.
    """
    __tablename__ = "pending_actions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    # org_id is what makes the approval queue tenant-safe. Without it every
    # approvals query had no org predicate at all, so GET /api/approvals listed
    # other tenants' tool_args and approve/reject mutated other tenants' rows
    # (while reporting 404, because the in-memory lookup missed).
    org_id: Mapped[str] = mapped_column(String(36), index=True, default="")
    agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id"), index=True, nullable=True)
    conversation_id: Mapped[str | None] = mapped_column(ForeignKey("conversations.id"), index=True, nullable=True)
    tool_name: Mapped[str] = mapped_column(String(255))
    tool_args: Mapped[dict] = mapped_column(JSON, default=dict)
    context_summary: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|approved|rejected|expired|consumed
    decided_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(nullable=True)
    consumed_at: Mapped[datetime | None] = mapped_column(nullable=True)
    # --- Batch 4 canonical approval governance columns ---
    requester: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    mission_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    task_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    action_type: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    operation: Mapped[str | None] = mapped_column(String(255), nullable=True)
    context: Mapped[dict] = mapped_column(JSON, default=dict)
    risk: Mapped[str] = mapped_column(String(20), default="low", index=True)
    action_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    requested_permissions: Mapped[list] = mapped_column(JSON, default=list)
    budget_impact: Mapped[float] = mapped_column(Float, default=0.0, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    authority: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decision: Mapped[str | None] = mapped_column(String(20), nullable=True, default="pending")
    evidence: Mapped[dict] = mapped_column(JSON, default=dict)


class Skill(Base, TimestampMixin, OrgScopedMixin):
    """Reusable skill patterns extracted from successful agent runs.

    agent_id is nullable: video CEvIs9y1uog reduction imports .md drafts as
    standalone skill rows (id-preserving: skill.id = source agent.id), so a
    skill can exist without an owning agent.
    """
    __tablename__ = "skills"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id"), index=True, nullable=True)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    skill_type: Mapped[str] = mapped_column(String(50), default="tool_pattern")
    content: Mapped[str] = mapped_column(Text, default="")
    input_schema: Mapped[dict] = mapped_column(JSON, default=dict)
    tags: Mapped[list] = mapped_column(JSON, default=list)
    usage_count: Mapped[int] = mapped_column(default=0)
    success_rate: Mapped[float] = mapped_column(default=1.0)
    source_conversation_id: Mapped[str | None] = mapped_column(ForeignKey("conversations.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)

    agent = relationship("Agent")


class OAuthAccount(Base, TimestampMixin):
    __tablename__ = "oauth_accounts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    provider: Mapped[str] = mapped_column(String(50), index=True)  # "google" | "github"
    provider_user_id: Mapped[str] = mapped_column(String(255), index=True)
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)


class DeadLetter(Base, TimestampMixin):
    """Failed inbound/outbound messages awaiting manual retry."""
    __tablename__ = "dead_letters"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    org_id: Mapped[str | None] = mapped_column(ForeignKey("organizations.id"), index=True, nullable=True)
    channel_type: Mapped[str] = mapped_column(String(50))
    channel_connection_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    conversation_id: Mapped[str | None] = mapped_column(ForeignKey("conversations.id"), index=True, nullable=True)
    direction: Mapped[str] = mapped_column(String(20))  # inbound|outbound
    job_name: Mapped[str] = mapped_column(String(255))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)  # full args to re-run job
    error: Mapped[str] = mapped_column(Text, default="")
    attempts: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(String(20), default="failed")  # failed|retried|resolved
    retried_at: Mapped[datetime | None] = mapped_column(nullable=True)


class AgentVersion(Base, TimestampMixin):
    """Immutable snapshot of agent config for versioning/rollback."""
    __tablename__ = "agent_versions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), index=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    name: Mapped[str] = mapped_column(String(255))
    system_prompt: Mapped[str] = mapped_column(Text, default="")
    llm_config: Mapped[dict] = mapped_column(JSON, default=dict)
    tools: Mapped[list] = mapped_column(JSON, default=list)
    memory_config: Mapped[dict] = mapped_column(JSON, default=dict)
    governance_config: Mapped[dict] = mapped_column(JSON, default=dict)
    agent_type: Mapped[str] = mapped_column(String(50), default="custom")
    change_note: Mapped[str] = mapped_column(Text, default="")


class SkillVersion(Base, TimestampMixin):
    """Immutable snapshot of a skill at publish time (restore source)."""
    __tablename__ = "skill_versions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    skill_id: Mapped[str] = mapped_column(ForeignKey("skills.id"), index=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    content: Mapped[str] = mapped_column(Text, default="")
    skill_type: Mapped[str] = mapped_column(String(50), default="tool_pattern")
    input_schema: Mapped[dict] = mapped_column(JSON, default=dict)
    tags: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="published")
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)


class Workflow(Base, TimestampMixin, OrgScopedMixin):
    """DAG workflow definition."""
    __tablename__ = "workflows"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    entry_node_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    timeout_seconds: Mapped[int] = mapped_column(default=120)
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft|active|archived
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)
    nodes = relationship("WorkflowNode", back_populates="workflow", cascade="all, delete-orphan", order_by="WorkflowNode.created_at")


class WorkflowNode(Base, TimestampMixin):
    """Node in workflow DAG — agent or tool."""
    __tablename__ = "workflow_nodes"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    workflow_id: Mapped[str] = mapped_column(ForeignKey("workflows.id"), index=True)
    label: Mapped[str] = mapped_column(String(255), default="")
    agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id"), nullable=True)
    tool_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    tool_args: Mapped[dict] = mapped_column(JSON, default=dict)
    depends_on: Mapped[list] = mapped_column(JSON, default=list)  # list[node_id]
    condition: Mapped[str | None] = mapped_column(Text, nullable=True)
    output_key: Mapped[str] = mapped_column(String(100), default="result")
    timeout_seconds: Mapped[int] = mapped_column(default=60)
    position: Mapped[dict] = mapped_column(JSON, default=dict)  # {x,y} for UI
    on_failure: Mapped[str] = mapped_column(String(20), default="fail")  # fail|continue|retry
    retry_count: Mapped[int] = mapped_column(default=0)
    workflow = relationship("Workflow", back_populates="nodes")


class WorkflowRun(Base, TimestampMixin):
    """Execution of a workflow."""
    __tablename__ = "workflow_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    workflow_id: Mapped[str] = mapped_column(ForeignKey("workflows.id"), index=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    conversation_id: Mapped[str | None] = mapped_column(ForeignKey("conversations.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|running|done|failed
    inputs: Mapped[dict] = mapped_column(JSON, default=dict)
    outputs: Mapped[dict] = mapped_column(JSON, default=dict)
    node_status: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str] = mapped_column(Text, default="")
    tokens: Mapped[int] = mapped_column(default=0)
    cost_usd: Mapped[float] = mapped_column(default=0.0)
    workflow = relationship("Workflow")


class Dataset(Base, TimestampMixin, OrgScopedMixin):
    """Eval dataset — reusable test cases for agent evaluation."""

    __tablename__ = "datasets"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    cases: Mapped[list] = mapped_column(JSON, default=list)  # [{input, expected}]
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)


class EvalRun(Base, TimestampMixin):
    """Persisted evaluation run."""

    __tablename__ = "eval_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), index=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    dataset_id: Mapped[str | None] = mapped_column(ForeignKey("datasets.id"), nullable=True)
    version_id: Mapped[str | None] = mapped_column(ForeignKey("agent_versions.id"), nullable=True)
    judge_model: Mapped[str] = mapped_column(String(100), default="openai/gpt-4o-mini")
    avg_score: Mapped[float] = mapped_column(default=0.0)
    results: Mapped[list] = mapped_column(JSON, default=list)
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)


class AutomationTrigger(Base, TimestampMixin):
    __tablename__ = "automation_triggers"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    workflow_id: Mapped[str] = mapped_column(ForeignKey("workflows.id"), index=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    type: Mapped[str] = mapped_column(String(30), index=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    is_active: Mapped[bool] = mapped_column(default=True)
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    webhook_path: Mapped[str | None] = mapped_column(String(255), nullable=True, unique=True, index=True)
    cron_expr: Mapped[str | None] = mapped_column(String(100), nullable=True)
    event_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(nullable=True)
    next_run_at: Mapped[datetime | None] = mapped_column(nullable=True)
    # Routine firing policies (cron): skip_if_active (default, matches the
    # claim-advance behaviour) | coalesce_if_active | always_enqueue;
    # catch-up for missed runs: skip_missed (default) | enqueue_missed_with_cap.
    concurrency_policy: Mapped[str] = mapped_column(String(30), default="skip_if_active")
    catch_up_policy: Mapped[str] = mapped_column(String(30), default="skip_missed")


class Credential(Base, TimestampMixin, OrgScopedMixin):
    __tablename__ = "credentials"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(255))
    cred_type: Mapped[str] = mapped_column(String(50))
    data_enc: Mapped[str] = mapped_column(Text, default="")
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)
    # Rotation state. Old rows keep working: active/1 needs no backfill.
    status: Mapped[str] = mapped_column(String(20), default="active", server_default="active", index=True)
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    rotated_at: Mapped[datetime | None] = mapped_column(nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # Persisted scope hints (e.g. {"agents": [...], "tools": [...]}). Runtime
    # enforcement is not wired here; an empty scope means legacy behaviour.
    scope: Mapped[dict] = mapped_column(JSON, default=dict, server_default=text("'{}'"))


class CredentialEvent(Base):
    """Append-only credential audit: creation, use, rotation, revocation."""

    __tablename__ = "credential_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    credential_id: Mapped[str] = mapped_column(
        ForeignKey("credentials.id", ondelete="CASCADE"), index=True
    )
    event: Mapped[str] = mapped_column(String(30), default="created")
    actor_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    actor_agent_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    from_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    to_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    details: Mapped[dict] = mapped_column(JSON, default=dict, server_default=text("'{}'"))
    created_at: Mapped[datetime] = mapped_column(default=_now)
    __table_args__ = (
        Index("ix_credential_events_org_created", "org_id", "created_at"),
        Index("ix_credential_events_cred_created", "credential_id", "created_at"),
    )


class CredentialScope(Base):
    """Which subject (agent/team/tool id) may resolve a credential.

    No rows means legacy unscoped access. Empty rows are never implied: a
    caller that wants to narrow access writes explicit rows.
    """

    __tablename__ = "credential_scopes"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    credential_id: Mapped[str] = mapped_column(
        ForeignKey("credentials.id", ondelete="CASCADE"), index=True
    )
    scope_type: Mapped[str] = mapped_column(String(20))  # agent|team|tool
    scope_id: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(default=_now)
    __table_args__ = (
        UniqueConstraint(
            "credential_id", "scope_type", "scope_id", name="uq_credential_scope"
        ),
    )


class UsageAttribution(Base):
    """Durable form of the attribution dict passed to track_usage.

    UsageRecord holds aggregate counters only; cost_kind/model/provider detail
    used to exist solely in logs. Rows here are evidence, not a billing ledger.
    """

    __tablename__ = "usage_attributions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    date: Mapped[str] = mapped_column(String(10), index=True)  # YYYY-MM-DD
    model: Mapped[str | None] = mapped_column(String(200), nullable=True)
    provider: Mapped[str | None] = mapped_column(String(100), nullable=True)
    cost_kind: Mapped[str] = mapped_column(String(20), default="internal", server_default="internal")
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    total_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cost_usd: Mapped[float] = mapped_column(default=0.0, server_default="0")
    attribution: Mapped[dict] = mapped_column(JSON, default=dict, server_default=text("'{}'"))
    created_at: Mapped[datetime] = mapped_column(default=_now, index=True)
    __table_args__ = (
        Index("ix_usage_attributions_org_date", "org_id", "date"),
        Index("ix_usage_attributions_org_model", "org_id", "model"),
    )


class WorkflowExecutionLog(Base, TimestampMixin):
    __tablename__ = "workflow_execution_logs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    run_id: Mapped[str] = mapped_column(ForeignKey("workflow_runs.id"), index=True)
    workflow_id: Mapped[str] = mapped_column(ForeignKey("workflows.id"), index=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    node_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    level: Mapped[str] = mapped_column(String(20), default="info")
    message: Mapped[str] = mapped_column(Text, default="")
    data: Mapped[dict] = mapped_column(JSON, default=dict)


class CrmDeal(Base, TimestampMixin, OrgScopedMixin):
    __tablename__ = "crm_deals"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    lead_name: Mapped[str] = mapped_column(String(255), default="")
    lead_email: Mapped[str] = mapped_column(String(255), default="", index=True)
    lead_phone: Mapped[str] = mapped_column(String(50), default="")
    stage: Mapped[str] = mapped_column(String(30), default="prospection", index=True)
    value: Mapped[float] = mapped_column(default=0.0)
    currency: Mapped[str] = mapped_column(String(10), default="BRL")
    score: Mapped[int] = mapped_column(default=0)
    cost_usd: Mapped[float] = mapped_column(default=0.0)
    source: Mapped[str] = mapped_column(String(50), default="whatsapp")
    agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id"), nullable=True, index=True)
    team_id: Mapped[str | None] = mapped_column(ForeignKey("teams.id"), nullable=True)
    pipeline: Mapped[str] = mapped_column(String(50), default="default")
    # C10: Forecast fields
    close_date: Mapped[datetime | None] = mapped_column(nullable=True, index=True)
    probability: Mapped[float] = mapped_column(default=0.0)
    # Authoritative links. Legacy extra_data mirrors are left untouched; they
    # stay readable, but new writes should use these columns. Nullable so old
    # rows (and ambiguous heuristic matches) are never rewritten by a migration.
    account_id: Mapped[str | None] = mapped_column(
        ForeignKey("crm_accounts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    contact_id: Mapped[str | None] = mapped_column(
        ForeignKey("crm_contacts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)

    agent = relationship("Agent")
    team = relationship("Team")
    # No relationship() to Account/Contact: those mappers live in
    # aios.core.crm_intelligence and importing them here would create a cycle.


class CrmDealVersion(Base, TimestampMixin):
    """Audit trail + versionamento para CRM — quem mudou o que e quando."""
    __tablename__ = "crm_deal_versions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    deal_id: Mapped[str] = mapped_column(ForeignKey("crm_deals.id", ondelete="CASCADE"), index=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    changed_by: Mapped[str | None] = mapped_column(String(36), nullable=True)  # user_id ou agent_id
    changed_by_type: Mapped[str] = mapped_column(String(20), default="agent")  # agent|human|system
    field: Mapped[str] = mapped_column(String(50))  # ex: stage, value, lead_email
    old_value: Mapped[str] = mapped_column(Text, default="")
    new_value: Mapped[str] = mapped_column(Text, default="")
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)

    deal = relationship("CrmDeal")


class EventRule(Base, TimestampMixin, OrgScopedMixin):
    """Tenant-scoped revenue event rule (Batch 5.2).

    trigger=event_type, condition (JSON guard), department, template, priority,
    dedupe_window_seconds, policy (dispatch|ignore).
    """

    __tablename__ = "event_rules"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    event_type: Mapped[str] = mapped_column(String(120), index=True)
    department: Mapped[str | None] = mapped_column(String(120), nullable=True)
    policy: Mapped[str] = mapped_column(String(20), default="dispatch")
    condition: Mapped[dict] = mapped_column(JSON, default=dict)
    priority: Mapped[int] = mapped_column(Integer, default=0)
    dedupe_window_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    enabled: Mapped[bool] = mapped_column(default=True)

    __table_args__ = (
        Index("ix_event_rules_org_event", "org_id", "event_type"),
    )


class KpiTarget(Base, TimestampMixin, OrgScopedMixin):
    """Authoritative KPI target record (was Organization.extra_data only).

    One target per (org, metric): the legacy JSON store had the same rule.
    Validation/baseline/evidence guardrails stay in aios.governance.kpi; the
    schema only guarantees identity, tenant scope and status as a string.
    """

    __tablename__ = "kpi_targets"
    __table_args__ = (
        UniqueConstraint("org_id", "metric_key", name="uq_kpi_target_org_metric"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    metric_key: Mapped[str] = mapped_column(String(100), index=True)
    target_value: Mapped[float] = mapped_column(default=0.0)
    baseline_value: Mapped[float] = mapped_column(default=0.0)
    baseline_window_days: Mapped[int] = mapped_column(Integer, default=0)
    evidence: Mapped[str] = mapped_column(Text, default="")
    owner: Mapped[str] = mapped_column(String(255), default="")
    balancing_metrics: Mapped[list] = mapped_column(JSON, default=list, server_default=text("'[]'"))
    status: Mapped[str] = mapped_column(String(20), default="active", server_default="active", index=True)  # active|review|retired
    provenance: Mapped[dict] = mapped_column(JSON, default=dict, server_default=text("'{}'"))
    guardrails: Mapped[dict] = mapped_column(JSON, default=dict, server_default=text("'{}'"))


class KpiTargetEvent(Base):
    """Append-only KPI target history; survives target deletion via SET NULL."""

    __tablename__ = "kpi_target_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    target_id: Mapped[str | None] = mapped_column(
        ForeignKey("kpi_targets.id", ondelete="SET NULL"), nullable=True, index=True
    )
    event: Mapped[str] = mapped_column(String(30))
    metric_key: Mapped[str] = mapped_column(String(100), index=True)
    from_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    to_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    actor_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    actor_org_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    at: Mapped[datetime] = mapped_column(default=_now)
    evidence: Mapped[str] = mapped_column(Text, default="")
    owner: Mapped[str] = mapped_column(String(255), default="")
    target_value: Mapped[float | None] = mapped_column(nullable=True)
    baseline_value: Mapped[float | None] = mapped_column(nullable=True)
    __table_args__ = (Index("ix_kpi_target_events_org_at", "org_id", "at"),)


class SalesGoal(Base, TimestampMixin, OrgScopedMixin):
    """Monthly sales target per org (optionally per team). Internal tool."""
    __tablename__ = "sales_goals"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    year_month: Mapped[str] = mapped_column(String(7), index=True)  # YYYY-MM
    target_brl: Mapped[float] = mapped_column(default=0.0)
    team_id: Mapped[str | None] = mapped_column(ForeignKey("teams.id"), nullable=True, index=True)  # None = org-wide
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)

    team = relationship("Team")


class WeeklySalesReport(Base, TimestampMixin, OrgScopedMixin):
    __tablename__ = "weekly_sales_reports"
    __table_args__ = (UniqueConstraint("org_id", "week_start", name="uq_weekly_sales_report_org_week"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    week_start: Mapped[datetime] = mapped_column(index=True)
    week_end: Mapped[datetime] = mapped_column()
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    email_status: Mapped[str] = mapped_column(String(30), default="pending")


class WeeklySalesRecommendation(Base, TimestampMixin, OrgScopedMixin):
    __tablename__ = "weekly_sales_recommendations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    report_id: Mapped[str] = mapped_column(ForeignKey("weekly_sales_reports.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(255))
    evidence: Mapped[str] = mapped_column(Text, default="")
    action: Mapped[str] = mapped_column(Text, default="")
    target_url: Mapped[str] = mapped_column(String(500), default="/dashboard/crm")
    tried: Mapped[bool | None] = mapped_column(nullable=True)
    outcome: Mapped[str] = mapped_column(Text, default="")


class SalesFunnel(Base, TimestampMixin, OrgScopedMixin):
    """Named deal pipeline shared by the Sales and Data teams.

    Sales owns the stage ladder and moves deals through it; the Data team reads
    the funnel and posts findings on it. Both work the same object — the split is
    about who may change what, enforced at the dashboard routes.

    Stages live in `extra_data["stages"]` as ordered slugs. A funnel is attached
    to CRM deals through CrmDeal.pipeline, so an existing pipeline can be adopted
    as a funnel without moving any deal.
    """

    __tablename__ = "sales_funnels"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    # Slug stored on CrmDeal.pipeline, so a funnel and a pipeline are the same key.
    pipeline: Mapped[str] = mapped_column(String(50), default="default", index=True)
    # Which agent types staff this funnel — drives routing, not permissions.
    sales_agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id"), nullable=True)
    data_agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id"), nullable=True)
    is_active: Mapped[bool] = mapped_column(default=True)
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)

    sales_agent = relationship("Agent", foreign_keys=[sales_agent_id])
    data_agent = relationship("Agent", foreign_keys=[data_agent_id])


class SalesPipelineAssessment(Base, TimestampMixin, OrgScopedMixin):
    """Owner-led sales discovery and its approved pipeline proposal."""
    __tablename__ = "sales_pipeline_assessments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    status: Mapped[str] = mapped_column(String(30), default="interview")
    answers: Mapped[dict] = mapped_column(JSON, default=dict)
    crm_evidence: Mapped[dict] = mapped_column(JSON, default=dict)
    proposal: Mapped[dict] = mapped_column(JSON, default=dict)
    funnel_id: Mapped[str | None] = mapped_column(ForeignKey("sales_funnels.id"), nullable=True)


class FunnelInsight(Base, TimestampMixin, OrgScopedMixin):
    """A Data-team finding posted on a funnel. Read-only to Sales.

    Kept separate from the funnel row so an insight has its own author, timestamp
    and lifecycle — the audit trail is the point of the Data domain here.
    """

    __tablename__ = "funnel_insights"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    funnel_id: Mapped[str] = mapped_column(ForeignKey("sales_funnels.id"), index=True)
    # Free-form finding, rendered as text. Deliberately not structured: the Data
    # team writes prose findings, the app does not second-guess them.
    finding: Mapped[str] = mapped_column(Text)
    # Which stage the finding is about ("" = funnel-wide).
    stage: Mapped[str] = mapped_column(String(30), default="")
    # Recommended action Sales can act on — the whole point of posting.
    recommendation: Mapped[str] = mapped_column(Text, default="")
    # Author: user_id or agent_id, plus which side wrote it.
    author_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    author_type: Mapped[str] = mapped_column(String(20), default="agent")  # data|sales|human
    # Sales acknowledging a finding does not edit its text.
    resolved: Mapped[bool] = mapped_column(default=False)

    funnel = relationship("SalesFunnel")


class VoiceRecording(Base, TimestampMixin, OrgScopedMixin):
    """Voice call recording with transcript for search and compliance."""
    __tablename__ = "voice_recordings"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    call_sid: Mapped[str] = mapped_column(String(255), index=True)
    conversation_id: Mapped[str | None] = mapped_column(ForeignKey("conversations.id"), nullable=True, index=True)
    channel_connection_id: Mapped[str | None] = mapped_column(ForeignKey("channel_connections.id"), nullable=True, index=True)
    from_number: Mapped[str] = mapped_column(String(50))
    to_number: Mapped[str] = mapped_column(String(50))
    direction: Mapped[str] = mapped_column(String(20))  # inbound|outbound
    duration_seconds: Mapped[int] = mapped_column(default=0)
    recording_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    recording_storage_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    transcript: Mapped[str | None] = mapped_column(Text, nullable=True)
    transcript_status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|completed|failed
    transcript_language: Mapped[str] = mapped_column(String(10), default="pt")
    cost_usd: Mapped[float] = mapped_column(default=0.0)
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)

    conversation = relationship("Conversation")


# =============================================================================
# Ruflo-inspired patterns: Persistent cross-session memory (AgentDB)
# =============================================================================

class AgentKnowledge(Base, TimestampMixin, OrgScopedMixin):
    """Persistent agent knowledge base — survives restarts, shared across sessions.
    
    AgentDB pattern: key-value knowledge with embeddings for similarity search.
    Stores facts, patterns, preferences, and learned behaviors.
    """
    __tablename__ = "agent_knowledge"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), index=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    knowledge_type: Mapped[str] = mapped_column(String(50))  # fact|pattern|preference|procedure|correction
    key: Mapped[str] = mapped_column(String(255), index=True)
    value: Mapped[str] = mapped_column(Text, default="")
    embedding: Mapped[list | None] = mapped_column(JSON, nullable=True)  # vector embedding for similarity
    confidence: Mapped[float] = mapped_column(default=1.0)  # 0.0-1.0
    source: Mapped[str] = mapped_column(String(50), default="agent")  # agent|human|eval|reflection
    usage_count: Mapped[int] = mapped_column(default=0)
    last_accessed: Mapped[datetime | None] = mapped_column(nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(nullable=True)
    tags: Mapped[list] = mapped_column(JSON, default=list)
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)

    agent = relationship("Agent")


class AgentLearning(Base, TimestampMixin, OrgScopedMixin):
    """Agent learning records — what worked, what didn't, for continuous improvement.
    
    AgentDB pattern: stores successful/failed patterns with context for future agents.
    """
    __tablename__ = "agent_learnings"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), index=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    learning_type: Mapped[str] = mapped_column(String(50))  # success_pattern|failure_pattern|optimization|correction
    trigger_context: Mapped[str] = mapped_column(Text, default="")  # what triggered this learning
    action_taken: Mapped[str] = mapped_column(Text, default="")  # what was done
    outcome: Mapped[str] = mapped_column(Text, default="")  # what happened
    success: Mapped[bool] = mapped_column(default=True)
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)  # tokens, latency, cost, score
    pattern_signature: Mapped[str] = mapped_column(String(64), index=True)  # hash for deduplication
    confidence: Mapped[float] = mapped_column(default=1.0)
    applied_count: Mapped[int] = mapped_column(default=0)  # how many times this was reused
    tags: Mapped[list] = mapped_column(JSON, default=list)
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)

    agent = relationship("Agent")


class AgentReflection(Base, TimestampMixin, OrgScopedMixin):
    """Agent self-reflection entries — post-task analysis for continuous improvement.
    
    AgentDB pattern: structured reflection after each task for meta-learning.
    """
    __tablename__ = "agent_reflections"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), index=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    conversation_id: Mapped[str | None] = mapped_column(ForeignKey("conversations.id"), nullable=True)
    task_summary: Mapped[str] = mapped_column(Text, default="")
    what_went_well: Mapped[str] = mapped_column(Text, default="")
    what_could_improve: Mapped[str] = mapped_column(Text, default="")
    key_insight: Mapped[str] = mapped_column(Text, default="")
    action_items: Mapped[list] = mapped_column(JSON, default=list)
    score: Mapped[float] = mapped_column(default=0.0)  # self-assessment 0-1
    tokens_used: Mapped[int] = mapped_column(default=0)
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)

    agent = relationship("Agent")


# =============================================================================
# Ruflo-inspired patterns: Swarm coordination enhancements
# =============================================================================

class TeamSwarmConfig(Base, TimestampMixin):
    """Swarm coordination configuration for teams — leader/worker patterns, consensus."""
    __tablename__ = "team_swarm_configs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    team_id: Mapped[str] = mapped_column(ForeignKey("teams.id"), unique=True, index=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    
    # Swarm mode
    swarm_mode: Mapped[str] = mapped_column(String(30), default="supervisor")  # supervisor|consensus|pipeline|mesh
    
    # Leader election
    leader_election: Mapped[str] = mapped_column(String(30), default="static")  # static|dynamic|performance
    leader_agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id"), nullable=True)
    leadership_ttl_seconds: Mapped[int] = mapped_column(default=3600)  # re-elect period
    
    # Task distribution
    task_distribution: Mapped[str] = mapped_column(String(30), default="round_robin")  # round_robin|skill_based|load_balanced|priority
    max_concurrent_tasks: Mapped[int] = mapped_column(default=10)
    task_timeout_seconds: Mapped[int] = mapped_column(default=300)
    
    # Consensus
    consensus_threshold: Mapped[float] = mapped_column(default=0.6)  # 0.0-1.0
    consensus_timeout_seconds: Mapped[int] = mapped_column(default=60)
    
    # Communication
    broadcast_enabled: Mapped[bool] = mapped_column(default=True)
    shared_memory_enabled: Mapped[bool] = mapped_column(default=True)
    shared_memory_ttl_hours: Mapped[int] = mapped_column(default=24)
    
    # Retry/Recovery
    max_retries: Mapped[int] = mapped_column(default=3)
    retry_backoff_seconds: Mapped[int] = mapped_column(default=5)
    failure_escalation: Mapped[str] = mapped_column(String(30), default="leader")  # leader|supervisor|human
    
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)


class SwarmTask(Base, TimestampMixin):
    """Distributed task in a swarm — tracked for coordination and observability."""
    __tablename__ = "swarm_tasks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    team_id: Mapped[str] = mapped_column(ForeignKey("teams.id"), index=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    conversation_id: Mapped[str | None] = mapped_column(ForeignKey("conversations.id"), nullable=True, index=True)
    
    task_id: Mapped[str] = mapped_column(String(64), index=True)  # external task ID
    task_type: Mapped[str] = mapped_column(String(50))  # agent_call|tool_call|consensus|broadcast
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    priority: Mapped[int] = mapped_column(default=0)
    
    assigned_agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id"), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(30), default="queued")  # queued|assigned|running|done|failed|consensus
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str] = mapped_column(Text, default="")
    
    depends_on: Mapped[list] = mapped_column(JSON, default=list)  # list[task_id]
    consensus_votes: Mapped[dict] = mapped_column(JSON, default=dict)  # {agent_id: vote}
    
    attempts: Mapped[int] = mapped_column(default=0)
    max_attempts: Mapped[int] = mapped_column(default=3)
    started_at: Mapped[datetime | None] = mapped_column(nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(nullable=True)
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)


class SwarmMessage(Base, TimestampMixin):
    """Inter-agent messages for swarm communication and shared memory."""
    __tablename__ = "swarm_messages"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    team_id: Mapped[str] = mapped_column(ForeignKey("teams.id"), index=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    swarm_task_id: Mapped[str | None] = mapped_column(ForeignKey("swarm_tasks.id"), nullable=True, index=True)
    
    sender_agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id"), nullable=True, index=True)
    recipient_agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id"), nullable=True, index=True)  # None = broadcast
    
    message_type: Mapped[str] = mapped_column(String(30))  # task|result|consensus|memory|heartbeat
    content: Mapped[dict] = mapped_column(JSON, default=dict)
    
    # For shared memory
    memory_key: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    memory_ttl_seconds: Mapped[int | None] = mapped_column(nullable=True)
    read_by: Mapped[list] = mapped_column(JSON, default=list)  # [agent_id]
    
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)


# =============================================================================
# SPARC Workflow Methodology
# =============================================================================

class SparcWorkflow(Base, TimestampMixin, OrgScopedMixin):
    """SPARC methodology workflow template — Spec, Pseudocode, Architect, Refine, Code, Test."""
    __tablename__ = "sparc_workflows"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id"), nullable=True, index=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    
    # Current phase
    current_phase: Mapped[str] = mapped_column(String(30), default="spec")  # spec|pseudocode|architect|refine|code|test|refactor
    phase_status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|in_progress|done|skipped
    
    # Phase outputs (JSON for flexibility)
    spec_output: Mapped[dict] = mapped_column(JSON, default=dict)
    pseudocode_output: Mapped[dict] = mapped_column(JSON, default=dict)
    architect_output: Mapped[dict] = mapped_column(JSON, default=dict)
    refine_output: Mapped[dict] = mapped_column(JSON, default=dict)
    code_output: Mapped[dict] = mapped_column(JSON, default=dict)
    test_output: Mapped[dict] = mapped_column(JSON, default=dict)
    refactor_output: Mapped[dict] = mapped_column(JSON, default=dict)
    
    # Context passed between phases
    context: Mapped[dict] = mapped_column(JSON, default=dict)
    
    # Iteration tracking
    iteration: Mapped[int] = mapped_column(default=1)
    max_iterations: Mapped[int] = mapped_column(default=3)
    
    status: Mapped[str] = mapped_column(String(20), default="active")  # active|completed|abandoned
    completed_at: Mapped[datetime | None] = mapped_column(nullable=True)
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)


class SparcPhaseLog(Base, TimestampMixin):
    """Log of each SPARC phase execution for audit and learning."""
    __tablename__ = "sparc_phase_logs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    sparc_workflow_id: Mapped[str] = mapped_column(ForeignKey("sparc_workflows.id"), index=True)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    
    phase: Mapped[str] = mapped_column(String(30))  # spec|pseudocode|architect|refine|code|test|refactor
    iteration: Mapped[int] = mapped_column(default=1)
    
    input_context: Mapped[dict] = mapped_column(JSON, default=dict)
    output: Mapped[dict] = mapped_column(JSON, default=dict)
    agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id"), nullable=True)
    
    status: Mapped[str] = mapped_column(String(20), default="in_progress")  # in_progress|completed|failed
    duration_seconds: Mapped[int] = mapped_column(default=0)
    tokens_used: Mapped[int] = mapped_column(default=0)
    error: Mapped[str] = mapped_column(Text, default="")
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)


# =============================================================================
# Background Learning/Optimization Workers
# =============================================================================

class LearningJob(Base, TimestampMixin):
    """Background learning jobs — pattern extraction, optimization, agent improvement."""
    __tablename__ = "learning_jobs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id"), nullable=True, index=True)
    
    job_type: Mapped[str] = mapped_column(String(50))  # pattern_extraction|optimization|skill_synthesis|memory_consolidation|eval_review
    trigger: Mapped[str] = mapped_column(String(50), default="scheduled")  # scheduled|threshold|manual|event
    
    status: Mapped[str] = mapped_column(String(30), default="queued")  # queued|running|completed|failed
    priority: Mapped[int] = mapped_column(default=0)
    
    input_config: Mapped[dict] = mapped_column(JSON, default=dict)  # time_range, filters, etc.
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str] = mapped_column(Text, default="")
    
    started_at: Mapped[datetime | None] = mapped_column(nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(nullable=True)
    duration_seconds: Mapped[int] = mapped_column(default=0)
    
    # For recurring jobs
    cron_expr: Mapped[str | None] = mapped_column(String(100), nullable=True)
    next_run_at: Mapped[datetime | None] = mapped_column(nullable=True, index=True)
    is_recurring: Mapped[bool] = mapped_column(default=False)
    
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)


class OptimizationRecord(Base, TimestampMixin):
    """Record of optimization attempts and their outcomes."""
    __tablename__ = "optimization_records"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id"), nullable=True, index=True)
    
    optimization_type: Mapped[str] = mapped_column(String(50))  # prompt|tools|memory|model|workflow|swarm
    target_metric: Mapped[str] = mapped_column(String(50))  # latency|cost|success_rate|tokens|quality_score
    
    before_value: Mapped[float] = mapped_column(default=0.0)
    after_value: Mapped[float] = mapped_column(default=0.0)
    improvement_pct: Mapped[float] = mapped_column(default=0.0)
    
    change_summary: Mapped[str] = mapped_column(Text, default="")
    change_details: Mapped[dict] = mapped_column(JSON, default=dict)
    
    validation_method: Mapped[str] = mapped_column(String(50))  # eval|shadow|canary|ab_test
    validation_score: Mapped[float] = mapped_column(default=0.0)
    is_accepted: Mapped[bool] = mapped_column(default=False)
    accepted_at: Mapped[datetime | None] = mapped_column(nullable=True)
    accepted_by: Mapped[str | None] = mapped_column(String(36), nullable=True)

    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)


# =============================================================================
# AIOS ↔ ARVO integration — Fase 1-persist (DB nonce + idempotency)
# =============================================================================


class IntegrationNonce(Base):
    """HMAC nonce dedup persistido — sobrevive restart, cross-instance."""

    __tablename__ = "integration_nonces"
    nonce: Mapped[str] = mapped_column(String(64), primary_key=True)
    peer: Mapped[str] = mapped_column(String(20), default="arvo")
    expires_at: Mapped[datetime] = mapped_column(index=True)
    created_at: Mapped[datetime] = mapped_column(default=_now)


class IntegrationEvent(Base):
    """Idempotency log para POST /events — deduplica por Idempotency-Key."""

    __tablename__ = "integration_events"
    idempotency_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    peer: Mapped[str] = mapped_column(String(20), default="arvo")
    type: Mapped[str] = mapped_column(String(64), default="")
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    response: Mapped[dict] = mapped_column(JSON, default=dict)
    expires_at: Mapped[datetime] = mapped_column(index=True)
    created_at: Mapped[datetime] = mapped_column(default=_now)


class IntegrationOutbox(Base, TimestampMixin):
    """Transactional outbox — pending events for async publish to peer."""

    __tablename__ = "integration_outbox"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    peer: Mapped[str] = mapped_column(String(20), default="arvo", index=True)
    event_type: Mapped[str] = mapped_column(String(64), default="", index=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    business_trace_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)  # pending|sent|failed
    attempts: Mapped[int] = mapped_column(default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(nullable=True)


class Budget(Base, TimestampMixin, OrgScopedMixin):
    """Orçamento criação (one_off) + operação (monthly) com escopo org ou avançado por agente/team."""

    __tablename__ = "budgets"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(100), default="Operação")
    type: Mapped[str] = mapped_column(String(20), default="operation")  # creation|operation
    amount_brl: Mapped[float] = mapped_column(default=0.0)
    period: Mapped[str] = mapped_column(String(20), default="monthly")  # monthly|one_off
    scope: Mapped[dict] = mapped_column(JSON, default=dict)  # {agents:[], teams:[], channels:[], categories:[]}
    country: Mapped[str] = mapped_column(String(5), default="BR")
    block_on_exceed: Mapped[bool] = mapped_column(default=True)
    alert_at: Mapped[list] = mapped_column(JSON, default=list)  # [80,90,100]


# --- WhatsApp guard state ---

class WhatsappContact(Base, TimestampMixin, OrgScopedMixin):
    """Durable per-number guard state.

    The in-memory guard in whatsapp_guard.py lost opt-outs and cooldowns on
    every deploy: someone who sent STOP could be messaged again as soon as the
    container restarted. Opt-out is a legal obligation (LGPD), not just a
    deliverability concern.
    """
    __tablename__ = "whatsapp_contacts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    number: Mapped[str] = mapped_column(String(20), index=True)
    state: Mapped[str] = mapped_column(String(20), default="active")  # active|opted_out|cooldown
    reason: Mapped[str] = mapped_column(String(64), default="")
    until: Mapped[datetime | None] = mapped_column(nullable=True)
    __table_args__ = (UniqueConstraint("org_id", "number", name="uq_whatsapp_contact_org_number"),)


class WhatsappEvent(Base, OrgScopedMixin):
    """Append-only signal feed the risk score is computed from."""
    __tablename__ = "whatsapp_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    instance: Mapped[str] = mapped_column(String(80), default="", index=True)
    kind: Mapped[str] = mapped_column(String(30), index=True)  # sent|blocked|ban_signal|http_403|http_429|disconnect|opted_out
    detail: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(default=_now, index=True)


class RefreshToken(Base):
    """Issued refresh tokens, so they can be revoked.

    Refresh tokens were stateless and unrotated: a 30-day token stayed valid
    after logout and after a password reset, so a leaked one could not be
    killed. Each refresh now consumes its `jti` and issues a new one, and
    logout/password-reset revoke every outstanding row for the user.
    """
    __tablename__ = "refresh_tokens"
    jti: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    expires_at: Mapped[datetime] = mapped_column(index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(default=None)
    # Set when this token is rotated or explicitly invalidated. Lets us reuse a
    # jti (an attacker replaying a consumed token) be told apart from theft.
    replaced_by: Mapped[str | None] = mapped_column(String(36), default=None)
    created_at: Mapped[datetime] = mapped_column(default=_now, index=True)


from aios.governance import ocp as _ocp  # noqa: E402,F401  (registers OCP tables)
from aios.governance import mission as _mission  # noqa: E402,F401  (registers mission tables)
from aios.governance import privacy as _privacy  # noqa: E402,F401  (registers privacy tables)
from aios.governance import security as _security  # noqa: E402,F401  (registers security tables)
from aios.governance import model_intelligence as _model_intel  # noqa: E402,F401  (registers model registry)
from aios.governance import capability_registry as _capabilities  # noqa: E402,F401  (registers capability tables)
from aios.governance import innovation as _innovation  # noqa: E402,F401  (registers experiment tables)
from aios.core import crm_intelligence as _crm_intel  # noqa: E402,F401  (registers CRM account tables)
from aios.core import lia as _lia  # noqa: E402,F401  (registers LIA tables)
from aios.core import br_empresas as _br_empresas  # noqa: E402,F401  (registers BR empresa tables)
from aios.governance import knowledge as _knowledge  # noqa: E402,F401  (registers knowledge tables)


class OwnerNotification(Base, TimestampMixin, OrgScopedMixin):
    """Slack→Telegram escalation state for one owner-facing message."""
    __tablename__ = "owner_notifications"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    channel_type: Mapped[str] = mapped_column(String(20))
    target: Mapped[str] = mapped_column(String(255))
    body: Mapped[str] = mapped_column(Text, default="")
    urgency: Mapped[str] = mapped_column(String(20), default="info")
    requires_ack: Mapped[bool] = mapped_column(default=False)
    deadline_at: Mapped[datetime | None] = mapped_column(default=None)
    acked_at: Mapped[datetime | None] = mapped_column(default=None)
    escalated_at: Mapped[datetime | None] = mapped_column(default=None)


# =============================================================================
# Finance / Legal system-of-record (additive, minimal, org-scoped)
# =============================================================================


class FinanceContract(Base, TimestampMixin, OrgScopedMixin):
    __tablename__ = "finance_contracts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    external_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    contract_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    customer_name: Mapped[str] = mapped_column(String(255), default="")
    customer_ref: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    account_id: Mapped[str | None] = mapped_column(
        ForeignKey("crm_accounts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    contact_id: Mapped[str | None] = mapped_column(
        ForeignKey("crm_contacts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    deal_id: Mapped[str | None] = mapped_column(
        ForeignKey("crm_deals.id", ondelete="SET NULL"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(30), default="draft", index=True)  # draft|active|suspended|terminated|cancelled
    currency: Mapped[str] = mapped_column(String(10), default="BRL")
    effective_at: Mapped[datetime | None] = mapped_column(nullable=True)
    ends_at: Mapped[datetime | None] = mapped_column(nullable=True)
    current_version_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)
    __table_args__ = (
        UniqueConstraint("org_id", "external_id", name="uq_finance_contracts_org_external_id"),
        UniqueConstraint("org_id", "idempotency_key", name="uq_finance_contracts_org_idempotency_key"),
        Index("ix_finance_contracts_org_status", "org_id", "status"),
    )


class FinanceContractVersion(Base, TimestampMixin, OrgScopedMixin):
    __tablename__ = "finance_contract_versions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    contract_id: Mapped[str] = mapped_column(
        ForeignKey("finance_contracts.id", ondelete="CASCADE"), index=True
    )
    version_number: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(30), default="draft", index=True)  # draft|pending_approval|approved|effective|superseded|void
    title: Mapped[str] = mapped_column(String(255), default="")
    terms: Mapped[str] = mapped_column(Text, default="")
    amount_minor: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    currency: Mapped[str] = mapped_column(String(10), default="BRL")
    effective_at: Mapped[datetime | None] = mapped_column(nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    source: Mapped[str] = mapped_column(String(50), default="manual")
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)
    __table_args__ = (
        UniqueConstraint("contract_id", "version_number", name="uq_finance_contract_versions_contract_version"),
        UniqueConstraint("org_id", "idempotency_key", name="uq_finance_contract_versions_org_idempotency_key"),
        Index("ix_finance_contract_versions_org_contract", "org_id", "contract_id"),
    )


class FinanceInvoice(Base, TimestampMixin, OrgScopedMixin):
    __tablename__ = "finance_invoices"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    external_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    invoice_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    contract_id: Mapped[str | None] = mapped_column(
        ForeignKey("finance_contracts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    contract_version_id: Mapped[str | None] = mapped_column(
        ForeignKey("finance_contract_versions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    account_id: Mapped[str | None] = mapped_column(
        ForeignKey("crm_accounts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    contact_id: Mapped[str | None] = mapped_column(
        ForeignKey("crm_contacts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(30), default="draft", index=True)  # draft|issued|partially_paid|paid|void|overdue
    currency: Mapped[str] = mapped_column(String(10), default="BRL")
    subtotal_minor: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    tax_minor: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    total_minor: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    amount_due_minor: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    issued_at: Mapped[datetime | None] = mapped_column(nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)
    __table_args__ = (
        UniqueConstraint("org_id", "external_id", name="uq_finance_invoices_org_external_id"),
        UniqueConstraint("org_id", "idempotency_key", name="uq_finance_invoices_org_idempotency_key"),
        Index("ix_finance_invoices_org_status_due", "org_id", "status", "due_at"),
    )


class FinanceInvoiceLine(Base, TimestampMixin, OrgScopedMixin):
    __tablename__ = "finance_invoice_lines"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    invoice_id: Mapped[str] = mapped_column(
        ForeignKey("finance_invoices.id", ondelete="CASCADE"), index=True
    )
    line_no: Mapped[int] = mapped_column(Integer, default=1)
    description: Mapped[str] = mapped_column(Text, default="")
    quantity: Mapped[float] = mapped_column(Numeric(18, 6), default=1)
    unit_amount_minor: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    line_amount_minor: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    tax_minor: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    currency: Mapped[str] = mapped_column(String(10), default="BRL")
    external_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)
    __table_args__ = (
        UniqueConstraint("invoice_id", "line_no", name="uq_finance_invoice_lines_invoice_line_no"),
        UniqueConstraint("org_id", "idempotency_key", name="uq_finance_invoice_lines_org_idempotency_key"),
        Index("ix_finance_invoice_lines_org_invoice", "org_id", "invoice_id"),
    )


class FinancePayment(Base, TimestampMixin, OrgScopedMixin):
    __tablename__ = "finance_payments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    external_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    invoice_id: Mapped[str | None] = mapped_column(
        ForeignKey("finance_invoices.id", ondelete="SET NULL"), nullable=True, index=True
    )
    provider: Mapped[str] = mapped_column(String(50), default="manual", index=True)
    provider_payment_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="pending", index=True)  # pending|succeeded|failed|cancelled|refunded
    amount_minor: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    currency: Mapped[str] = mapped_column(String(10), default="BRL")
    paid_at: Mapped[datetime | None] = mapped_column(nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)
    __table_args__ = (
        UniqueConstraint("org_id", "external_id", name="uq_finance_payments_org_external_id"),
        UniqueConstraint("org_id", "idempotency_key", name="uq_finance_payments_org_idempotency_key"),
        UniqueConstraint("org_id", "provider", "provider_payment_id", name="uq_finance_payments_org_provider_payment_id"),
        Index("ix_finance_payments_org_status", "org_id", "status"),
    )


class FinanceRefund(Base, TimestampMixin, OrgScopedMixin):
    __tablename__ = "finance_refunds"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    external_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    payment_id: Mapped[str | None] = mapped_column(
        ForeignKey("finance_payments.id", ondelete="SET NULL"), nullable=True, index=True
    )
    invoice_id: Mapped[str | None] = mapped_column(
        ForeignKey("finance_invoices.id", ondelete="SET NULL"), nullable=True, index=True
    )
    provider: Mapped[str] = mapped_column(String(50), default="manual", index=True)
    provider_refund_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="pending", index=True)  # pending|succeeded|failed|cancelled
    amount_minor: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    currency: Mapped[str] = mapped_column(String(10), default="BRL")
    reason: Mapped[str] = mapped_column(Text, default="")
    refunded_at: Mapped[datetime | None] = mapped_column(nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)
    __table_args__ = (
        UniqueConstraint("org_id", "external_id", name="uq_finance_refunds_org_external_id"),
        UniqueConstraint("org_id", "idempotency_key", name="uq_finance_refunds_org_idempotency_key"),
        UniqueConstraint("org_id", "provider", "provider_refund_id", name="uq_finance_refunds_org_provider_refund_id"),
        Index("ix_finance_refunds_org_status", "org_id", "status"),
    )


class FinanceLedgerEntry(Base, TimestampMixin, OrgScopedMixin):
    """Append-only-ish ledger record. Corrections should be compensating entries."""
    __tablename__ = "finance_ledger_entries"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    external_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    entry_type: Mapped[str] = mapped_column(String(40), index=True)  # invoice_issue|payment|refund|adjustment|reversal
    direction: Mapped[str] = mapped_column(String(10), default="debit")  # debit|credit
    account_code: Mapped[str] = mapped_column(String(64), default="")
    amount_minor: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    currency: Mapped[str] = mapped_column(String(10), default="BRL")
    occurred_at: Mapped[datetime] = mapped_column(default=_now, index=True)
    contract_id: Mapped[str | None] = mapped_column(
        ForeignKey("finance_contracts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    invoice_id: Mapped[str | None] = mapped_column(
        ForeignKey("finance_invoices.id", ondelete="SET NULL"), nullable=True, index=True
    )
    payment_id: Mapped[str | None] = mapped_column(
        ForeignKey("finance_payments.id", ondelete="SET NULL"), nullable=True, index=True
    )
    refund_id: Mapped[str | None] = mapped_column(
        ForeignKey("finance_refunds.id", ondelete="SET NULL"), nullable=True, index=True
    )
    reverses_entry_id: Mapped[str | None] = mapped_column(
        ForeignKey("finance_ledger_entries.id", ondelete="SET NULL"), nullable=True, index=True
    )
    source_system: Mapped[str] = mapped_column(String(50), default="aios")
    source_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    posted_at: Mapped[datetime | None] = mapped_column(nullable=True)
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)
    __table_args__ = (
        UniqueConstraint("org_id", "external_id", name="uq_finance_ledger_entries_org_external_id"),
        UniqueConstraint("org_id", "idempotency_key", name="uq_finance_ledger_entries_org_idempotency_key"),
        Index("ix_finance_ledger_entries_org_occurred", "org_id", "occurred_at"),
        Index("ix_finance_ledger_entries_org_type", "org_id", "entry_type"),
    )


class BusinessIdempotencyRecord(Base):
    """Durable side-effect idempotency claim for business execution."""

    __tablename__ = "business_idempotency_records"

    scope: Mapped[str] = mapped_column(String(64), primary_key=True, default="global")
    idempotency_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    status: Mapped[str] = mapped_column(String(20), default="processing")  # processing|completed|failed
    adapter: Mapped[str] = mapped_column(String(64), default="")
    action: Mapped[str] = mapped_column(String(128), default="")
    org_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    result_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=_now)
    updated_at: Mapped[datetime] = mapped_column(default=_now, onupdate=_now)

    __table_args__ = (
        UniqueConstraint("scope", "idempotency_key", name="uq_business_idempotency_scope_key"),
    )


class PlatformSetting(Base, TimestampMixin):
    """Operator-tunable process knobs, persisted for the next boot.

    Worker concurrency and DB pool size are constructor/engine arguments: they
    cannot change in a live process. The container entrypoint reads this table
    before starting app/worker, so the dashboard writes here instead of asking
    an operator to edit compose env and redeploy.
    """

    __tablename__ = "platform_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(255), default="")
    updated_by: Mapped[str] = mapped_column(String(36), default="")

from aios.governance.arvo import models as _arvo_models  # noqa: E402,F401  (registers ARVO-absorbed tables)


# =============================================================================
# Native scheduling core (replaces Google Calendar + Cal.com)
# All datetimes naive UTC. Org-scoped; owner_user_id/owner_agent_id are loose
# string links ("" = unset) so scheduling works before user/agent provisioning.
# =============================================================================

class CalendarEvent(Base, TimestampMixin, OrgScopedMixin):
    __tablename__ = "calendar_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    owner_user_id: Mapped[str] = mapped_column(String(36), default="", index=True)
    owner_agent_id: Mapped[str] = mapped_column(String(36), default="", index=True)
    calendar_name: Mapped[str] = mapped_column(String(80), default="Pessoal")
    kind: Mapped[str] = mapped_column(String(20), default="meeting")  # meeting|unavailable|focus|open_for_agents
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    location: Mapped[str] = mapped_column(String(255), default="")
    meeting_url: Mapped[str] = mapped_column(String(500), default="")
    start_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    end_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    timezone: Mapped[str] = mapped_column(String(40), default="America/Sao_Paulo")
    all_day: Mapped[bool] = mapped_column(default=False)
    status: Mapped[str] = mapped_column(String(20), default="confirmed", index=True)  # confirmed|cancelled
    recurrence: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=None)
    exception_of_id: Mapped[str | None] = mapped_column(ForeignKey("calendar_events.id"), nullable=True, index=True)
    occurrence_start: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    source: Mapped[str] = mapped_column(String(40), default="manual")
    deal_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    contact_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_by: Mapped[str] = mapped_column(String(36), default="")
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)


class EventAttendee(Base, TimestampMixin, OrgScopedMixin):
    __tablename__ = "event_attendees"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    event_id: Mapped[str] = mapped_column(ForeignKey("calendar_events.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    email: Mapped[str] = mapped_column(String(255), default="", index=True)
    phone: Mapped[str] = mapped_column(String(50), default="")
    response_status: Mapped[str] = mapped_column(String(20), default="unknown")


class EventReminder(Base, TimestampMixin, OrgScopedMixin):
    __tablename__ = "event_reminders"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    event_id: Mapped[str] = mapped_column(ForeignKey("calendar_events.id", ondelete="CASCADE"), index=True)
    remind_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    channels: Mapped[list] = mapped_column(JSON, default=list)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class PersonalTask(Base, TimestampMixin, OrgScopedMixin):
    __tablename__ = "personal_tasks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    owner_user_id: Mapped[str] = mapped_column(String(36), default="", index=True)
    title: Mapped[str] = mapped_column(String(255))
    notes: Mapped[str] = mapped_column(Text, default="")
    due_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    remind_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    remind_sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)  # open|done|dropped
    priority: Mapped[int] = mapped_column(Integer, default=3)
    block_start: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    block_end: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    source: Mapped[str] = mapped_column(String(40), default="assistant")
    deal_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    event_id: Mapped[str | None] = mapped_column(
        ForeignKey("calendar_events.id", ondelete="SET NULL"), nullable=True
    )
    requested_by_agent_id: Mapped[str] = mapped_column(String(36), default="")
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)


class ScheduleEventType(Base, TimestampMixin, OrgScopedMixin):
    __tablename__ = "schedule_event_types"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    owner_user_id: Mapped[str] = mapped_column(String(36), default="", index=True)
    owner_agent_id: Mapped[str] = mapped_column(String(36), default="", index=True)
    slug: Mapped[str] = mapped_column(String(80), index=True)
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    duration_min: Mapped[int] = mapped_column(Integer, default=30)
    slot_interval_min: Mapped[int] = mapped_column(Integer, default=15)
    buffer_before_min: Mapped[int] = mapped_column(Integer, default=0)
    buffer_after_min: Mapped[int] = mapped_column(Integer, default=0)
    min_notice_min: Mapped[int] = mapped_column(Integer, default=60)
    max_advance_days: Mapped[int] = mapped_column(Integer, default=30)
    timezone: Mapped[str] = mapped_column(String(40), default="America/Sao_Paulo")
    # weekday int 0=Mon..6 -> ["08:00","18:00"] or null; empty dict = Mon-Fri 08-18
    working_hours: Mapped[dict] = mapped_column(JSON, default=dict)
    location: Mapped[str] = mapped_column(String(255), default="")
    meeting_url: Mapped[str] = mapped_column(String(500), default="")
    enabled: Mapped[bool] = mapped_column(default=True)
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)
    __table_args__ = (
        UniqueConstraint("org_id", "slug", name="uq_schedule_event_types_org_slug"),
    )


class ScheduleRequest(Base, TimestampMixin, OrgScopedMixin):
    """Agent -> owner scheduling request (propose/accept/decline/counter)."""
    __tablename__ = "schedule_requests"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    owner_user_id: Mapped[str] = mapped_column(String(36), index=True)
    requesting_agent_id: Mapped[str] = mapped_column(String(36), default="", index=True)
    requesting_team_id: Mapped[str] = mapped_column(String(36), default="")
    reason: Mapped[str] = mapped_column(Text)
    decision_needed: Mapped[str] = mapped_column(Text)
    materials: Mapped[str] = mapped_column(Text, default="")
    duration_min: Mapped[int] = mapped_column(Integer, default=30)
    urgency: Mapped[str] = mapped_column(String(20), default="normal")
    status: Mapped[str] = mapped_column(String(20), default="proposed", index=True)  # proposed|accepted|declined|countered|expired|cancelled
    proposed_start: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    proposed_end: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    counter_count: Mapped[int] = mapped_column(Integer, default=0)
    event_id: Mapped[str | None] = mapped_column(ForeignKey("calendar_events.id"), nullable=True)
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decision_note: Mapped[str] = mapped_column(Text, default="")
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)


class MeetingSession(Base, TimestampMixin, OrgScopedMixin):
    """One AIOS Meet room lifecycle (LiveKit room_name is the join key)."""
    __tablename__ = "meeting_sessions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    room_name: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    calendar_event_id: Mapped[str | None] = mapped_column(
        ForeignKey("calendar_events.id", ondelete="SET NULL"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(String(255), default="")
    status: Mapped[str] = mapped_column(String(20), default="scheduled", index=True)  # scheduled|live|ended
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    duration_seconds: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    summary: Mapped[str] = mapped_column(Text, default="")
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)


class MeetingTranscriptSegment(Base, TimestampMixin, OrgScopedMixin):
    __tablename__ = "meeting_transcript_segments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    session_id: Mapped[str] = mapped_column(ForeignKey("meeting_sessions.id", ondelete="CASCADE"), index=True)
    speaker_name: Mapped[str] = mapped_column(String(255), default="")
    speaker_identity: Mapped[str] = mapped_column(String(255), default="")
    text: Mapped[str] = mapped_column(Text, default="")
    seg_at: Mapped[datetime] = mapped_column(DateTime, index=True)  # naive UTC, segment time


class CoachReport(Base, TimestampMixin, OrgScopedMixin):
    """Sales-call coaching analysis (score + objections + next steps)."""
    __tablename__ = "coach_reports"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    title: Mapped[str] = mapped_column(String(255), default="")
    source_type: Mapped[str] = mapped_column(String(20), default="text")  # text|meet_session
    source_ref: Mapped[str] = mapped_column(String(120), default="")  # meet room_name when meet_session
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    analysis: Mapped[dict] = mapped_column(JSON, default=dict)
    created_by: Mapped[str] = mapped_column(String(36), default="")
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)


class CoachDrill(Base, TimestampMixin, OrgScopedMixin):
    """Objection simulation drill (AI prospect) with final grade."""
    __tablename__ = "coach_drills"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    objection_type: Mapped[str] = mapped_column(String(30), default="preco")
    persona_name: Mapped[str] = mapped_column(String(120), default="")
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)  # active|done
    messages: Mapped[list] = mapped_column(JSON, default=list)
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    feedback: Mapped[dict] = mapped_column(JSON, default=dict)
    created_by: Mapped[str] = mapped_column(String(36), default="")
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)
