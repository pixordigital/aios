"""meeting core: meeting_sessions + meeting_transcript_segments (AIOS Meet/LiveKit)

All datetimes naive UTC. down_revision = pa1b2c3d4e5f (native schedule head).
"""

revision = "mb1c2d3e4f5a"
down_revision = "pa1b2c3d4e5f"

from alembic import op
import sqlalchemy as sa


def _has_table(name: str) -> bool:
    return name in sa.inspect(op.get_bind()).get_table_names()


def upgrade():
    if not _has_table("meeting_sessions"):
        op.create_table(
            "meeting_sessions",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("org_id", sa.String(36), sa.ForeignKey("organizations.id"), nullable=False, index=True),
            sa.Column("room_name", sa.String(120), nullable=False, unique=True, index=True),
            sa.Column("calendar_event_id", sa.String(36), sa.ForeignKey("calendar_events.id", ondelete="SET NULL"), nullable=True, index=True),
            sa.Column("title", sa.String(255), nullable=False, server_default=""),
            sa.Column("status", sa.String(20), nullable=False, server_default="scheduled", index=True),
            sa.Column("started_at", sa.DateTime, nullable=True, index=True),
            sa.Column("ended_at", sa.DateTime, nullable=True),
            sa.Column("duration_seconds", sa.Integer, nullable=False, server_default="0"),
            sa.Column("summary", sa.Text, nullable=False, server_default=""),
            sa.Column("extra_data", sa.JSON, nullable=False, server_default="{}"),
            sa.Column("created_at", sa.DateTime, nullable=False),
            sa.Column("updated_at", sa.DateTime, nullable=False),
        )
    if not _has_table("meeting_transcript_segments"):
        op.create_table(
            "meeting_transcript_segments",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("org_id", sa.String(36), sa.ForeignKey("organizations.id"), nullable=False, index=True),
            sa.Column("session_id", sa.String(36), sa.ForeignKey("meeting_sessions.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("speaker_name", sa.String(255), nullable=False, server_default=""),
            sa.Column("speaker_identity", sa.String(255), nullable=False, server_default=""),
            sa.Column("text", sa.Text, nullable=False, server_default=""),
            sa.Column("seg_at", sa.DateTime, nullable=False, index=True),
            sa.Column("created_at", sa.DateTime, nullable=False),
            sa.Column("updated_at", sa.DateTime, nullable=False),
        )


def downgrade():
    if _has_table("meeting_transcript_segments"):
        op.drop_table("meeting_transcript_segments")
    if _has_table("meeting_sessions"):
        op.drop_table("meeting_sessions")
