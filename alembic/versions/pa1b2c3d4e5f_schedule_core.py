"""schedule core: calendar_events, attendees, reminders, personal_tasks,
schedule_event_types, schedule_requests (native Google Calendar + Cal.com replacement)

All datetimes naive UTC. down_revision is the single head at authoring time
(c9d8e7f6a5b4); the brief suggested z6a7b8c9d0e1 but `alembic heads` reported
c9d8e7f6a5b4, so this chains off the real head.
"""

revision = "pa1b2c3d4e5f"
down_revision = "c9d8e7f6a5b4"

from alembic import op
import sqlalchemy as sa


def _has_table(name: str) -> bool:
    return name in sa.inspect(op.get_bind()).get_table_names()


def upgrade():
    if not _has_table("calendar_events"):
        op.create_table(
            "calendar_events",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("org_id", sa.String(36), sa.ForeignKey("organizations.id"), nullable=False, index=True),
            sa.Column("owner_user_id", sa.String(36), nullable=False, server_default="", index=True),
            sa.Column("owner_agent_id", sa.String(36), nullable=False, server_default="", index=True),
            sa.Column("calendar_name", sa.String(80), nullable=False, server_default="Pessoal"),
            sa.Column("kind", sa.String(20), nullable=False, server_default="meeting"),
            sa.Column("title", sa.String(255), nullable=False),
            sa.Column("description", sa.Text, nullable=False, server_default=""),
            sa.Column("location", sa.String(255), nullable=False, server_default=""),
            sa.Column("meeting_url", sa.String(500), nullable=False, server_default=""),
            sa.Column("start_at", sa.DateTime, nullable=False, index=True),
            sa.Column("end_at", sa.DateTime, nullable=False, index=True),
            sa.Column("timezone", sa.String(40), nullable=False, server_default="America/Sao_Paulo"),
            sa.Column("all_day", sa.Boolean, nullable=False, server_default=sa.false()),
            sa.Column("status", sa.String(20), nullable=False, server_default="confirmed", index=True),
            sa.Column("recurrence", sa.JSON, nullable=True),
            sa.Column("exception_of_id", sa.String(36), sa.ForeignKey("calendar_events.id"), nullable=True, index=True),
            sa.Column("occurrence_start", sa.DateTime, nullable=True, index=True),
            sa.Column("source", sa.String(40), nullable=False, server_default="manual"),
            sa.Column("deal_id", sa.String(36), nullable=True, index=True),
            sa.Column("contact_id", sa.String(36), nullable=True),
            sa.Column("created_by", sa.String(36), nullable=False, server_default=""),
            sa.Column("extra_data", sa.JSON, nullable=False, server_default="{}"),
            sa.Column("created_at", sa.DateTime, nullable=False),
            sa.Column("updated_at", sa.DateTime, nullable=False),
        )
    if not _has_table("event_attendees"):
        op.create_table(
            "event_attendees",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("org_id", sa.String(36), sa.ForeignKey("organizations.id"), nullable=False, index=True),
            sa.Column("event_id", sa.String(36), sa.ForeignKey("calendar_events.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("name", sa.String(255), nullable=False, server_default=""),
            sa.Column("email", sa.String(255), nullable=False, server_default="", index=True),
            sa.Column("phone", sa.String(50), nullable=False, server_default=""),
            sa.Column("response_status", sa.String(20), nullable=False, server_default="unknown"),
            sa.Column("created_at", sa.DateTime, nullable=False),
            sa.Column("updated_at", sa.DateTime, nullable=False),
        )
    if not _has_table("event_reminders"):
        op.create_table(
            "event_reminders",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("org_id", sa.String(36), sa.ForeignKey("organizations.id"), nullable=False, index=True),
            sa.Column("event_id", sa.String(36), sa.ForeignKey("calendar_events.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("remind_at", sa.DateTime, nullable=False, index=True),
            sa.Column("channels", sa.JSON, nullable=False, server_default="[]"),
            sa.Column("sent_at", sa.DateTime, nullable=True),
            sa.Column("created_at", sa.DateTime, nullable=False),
            sa.Column("updated_at", sa.DateTime, nullable=False),
        )
    if not _has_table("personal_tasks"):
        op.create_table(
            "personal_tasks",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("org_id", sa.String(36), sa.ForeignKey("organizations.id"), nullable=False, index=True),
            sa.Column("owner_user_id", sa.String(36), nullable=False, server_default="", index=True),
            sa.Column("title", sa.String(255), nullable=False),
            sa.Column("notes", sa.Text, nullable=False, server_default=""),
            sa.Column("due_at", sa.DateTime, nullable=True, index=True),
            sa.Column("remind_at", sa.DateTime, nullable=True, index=True),
            sa.Column("remind_sent_at", sa.DateTime, nullable=True),
            sa.Column("status", sa.String(20), nullable=False, server_default="open", index=True),
            sa.Column("priority", sa.Integer, nullable=False, server_default="3"),
            sa.Column("block_start", sa.DateTime, nullable=True),
            sa.Column("block_end", sa.DateTime, nullable=True),
            sa.Column("source", sa.String(40), nullable=False, server_default="assistant"),
            sa.Column("deal_id", sa.String(36), nullable=True, index=True),
            sa.Column("event_id", sa.String(36), sa.ForeignKey("calendar_events.id", ondelete="SET NULL"), nullable=True),
            sa.Column("requested_by_agent_id", sa.String(36), nullable=False, server_default=""),
            sa.Column("extra_data", sa.JSON, nullable=False, server_default="{}"),
            sa.Column("created_at", sa.DateTime, nullable=False),
            sa.Column("updated_at", sa.DateTime, nullable=False),
        )
    if not _has_table("schedule_event_types"):
        op.create_table(
            "schedule_event_types",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("org_id", sa.String(36), sa.ForeignKey("organizations.id"), nullable=False, index=True),
            sa.Column("owner_user_id", sa.String(36), nullable=False, server_default="", index=True),
            sa.Column("owner_agent_id", sa.String(36), nullable=False, server_default="", index=True),
            sa.Column("slug", sa.String(80), nullable=False, index=True),
            sa.Column("title", sa.String(255), nullable=False),
            sa.Column("description", sa.Text, nullable=False, server_default=""),
            sa.Column("duration_min", sa.Integer, nullable=False, server_default="30"),
            sa.Column("slot_interval_min", sa.Integer, nullable=False, server_default="15"),
            sa.Column("buffer_before_min", sa.Integer, nullable=False, server_default="0"),
            sa.Column("buffer_after_min", sa.Integer, nullable=False, server_default="0"),
            sa.Column("min_notice_min", sa.Integer, nullable=False, server_default="60"),
            sa.Column("max_advance_days", sa.Integer, nullable=False, server_default="30"),
            sa.Column("timezone", sa.String(40), nullable=False, server_default="America/Sao_Paulo"),
            sa.Column("working_hours", sa.JSON, nullable=False, server_default="{}"),
            sa.Column("location", sa.String(255), nullable=False, server_default=""),
            sa.Column("meeting_url", sa.String(500), nullable=False, server_default=""),
            sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.true()),
            sa.Column("extra_data", sa.JSON, nullable=False, server_default="{}"),
            sa.Column("created_at", sa.DateTime, nullable=False),
            sa.Column("updated_at", sa.DateTime, nullable=False),
            sa.UniqueConstraint("org_id", "slug", name="uq_schedule_event_types_org_slug"),
        )
    if not _has_table("schedule_requests"):
        op.create_table(
            "schedule_requests",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("org_id", sa.String(36), sa.ForeignKey("organizations.id"), nullable=False, index=True),
            sa.Column("owner_user_id", sa.String(36), nullable=False, index=True),
            sa.Column("requesting_agent_id", sa.String(36), nullable=False, server_default="", index=True),
            sa.Column("requesting_team_id", sa.String(36), nullable=False, server_default=""),
            sa.Column("reason", sa.Text, nullable=False),
            sa.Column("decision_needed", sa.Text, nullable=False),
            sa.Column("materials", sa.Text, nullable=False, server_default=""),
            sa.Column("duration_min", sa.Integer, nullable=False, server_default="30"),
            sa.Column("urgency", sa.String(20), nullable=False, server_default="normal"),
            sa.Column("status", sa.String(20), nullable=False, server_default="proposed", index=True),
            sa.Column("proposed_start", sa.DateTime, nullable=True),
            sa.Column("proposed_end", sa.DateTime, nullable=True),
            sa.Column("counter_count", sa.Integer, nullable=False, server_default="0"),
            sa.Column("event_id", sa.String(36), sa.ForeignKey("calendar_events.id"), nullable=True),
            sa.Column("deadline_at", sa.DateTime, nullable=True),
            sa.Column("expires_at", sa.DateTime, nullable=True, index=True),
            sa.Column("decided_at", sa.DateTime, nullable=True),
            sa.Column("decision_note", sa.Text, nullable=False, server_default=""),
            sa.Column("extra_data", sa.JSON, nullable=False, server_default="{}"),
            sa.Column("created_at", sa.DateTime, nullable=False),
            sa.Column("updated_at", sa.DateTime, nullable=False),
        )


def downgrade():
    for t in (
        "schedule_requests",
        "schedule_event_types",
        "personal_tasks",
        "event_reminders",
        "event_attendees",
        "calendar_events",
    ):
        if _has_table(t):
            op.drop_table(t)
