"""Create ticket lifecycle, verification and history tables.

Revision ID: 0003_create_tickets
Revises: 0002_create_users
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_create_tickets"
down_revision: str | None = "0002_create_users"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # Additive migration: existing users and credentials are preserved.
    op.create_table(
        "tickets",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("service_name", sa.String(length=100), nullable=False),
        sa.Column("severity", sa.String(length=16), server_default="MEDIUM", nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("logs", sa.Text(), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="PENDING", nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("resolved_by", sa.UUID(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(status IN ('PENDING','IN_PROGRESS') AND resolved_by IS NULL AND resolved_at "
            "IS NULL AND closed_at IS NULL) OR (status='RESOLVED' AND resolved_by IS NOT "
            "NULL AND resolved_at IS NOT NULL AND closed_at IS NULL) OR (status='CLOSED' "
            "AND resolved_by IS NOT NULL AND resolved_at IS NOT NULL AND closed_at IS NOT "
            "NULL)",
            name=op.f("ck_tickets_resolution_fields"),
        ),
        sa.CheckConstraint(
            "severity IN ('LOW','MEDIUM','HIGH','CRITICAL')",
            name=op.f("ck_tickets_severity_allowed"),
        ),
        sa.CheckConstraint(
            "status IN ('PENDING', 'IN_PROGRESS', 'RESOLVED', 'CLOSED')",
            name=op.f("ck_tickets_status_allowed"),
        ),
        sa.CheckConstraint(
            "char_length(btrim(description)) BETWEEN 1 AND 10000",
            name=op.f("ck_tickets_description_length"),
        ),
        sa.CheckConstraint(
            "char_length(btrim(service_name)) BETWEEN 1 AND 100",
            name=op.f("ck_tickets_service_length"),
        ),
        sa.CheckConstraint(
            "char_length(btrim(title)) BETWEEN 1 AND 200", name=op.f("ck_tickets_title_length")
        ),
        sa.CheckConstraint(
            "logs IS NULL OR char_length(logs) <= 20000", name=op.f("ck_tickets_logs_length")
        ),
        sa.CheckConstraint("version > 0", name=op.f("ck_tickets_version_positive")),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_tickets_created_by_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["resolved_by"],
            ["users.id"],
            name=op.f("fk_tickets_resolved_by_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tickets")),
    )
    op.create_index(
        "ix_tickets_created_by_created_at", "tickets", ["created_by", "created_at"], unique=False
    )
    op.create_index(
        "ix_tickets_status_created_at", "tickets", ["status", "created_at"], unique=False
    )
    op.create_table(
        "ticket_verifications",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("ticket_id", sa.UUID(), nullable=False),
        sa.Column("recorded_by", sa.UUID(), nullable=False),
        sa.Column("ticket_version", sa.Integer(), nullable=False),
        sa.Column("is_successful", sa.Boolean(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("details", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "char_length(btrim(summary)) BETWEEN 1 AND 2000",
            name=op.f("ck_ticket_verifications_summary_length"),
        ),
        sa.CheckConstraint(
            "details IS NULL OR char_length(details) <= 10000",
            name=op.f("ck_ticket_verifications_details_length"),
        ),
        sa.CheckConstraint(
            "ticket_version > 0", name=op.f("ck_ticket_verifications_version_positive")
        ),
        sa.ForeignKeyConstraint(
            ["recorded_by"],
            ["users.id"],
            name=op.f("fk_ticket_verifications_recorded_by_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["tickets.id"],
            name=op.f("fk_ticket_verifications_ticket_id_tickets"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ticket_verifications")),
        sa.UniqueConstraint(
            "ticket_id", "ticket_version", name="uq_ticket_verifications_ticket_version"
        ),
    )
    op.create_table(
        "ticket_history",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("ticket_id", sa.UUID(), nullable=False),
        sa.Column("actor_id", sa.UUID(), nullable=False),
        sa.Column("ticket_version", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("from_status", sa.String(length=16), nullable=True),
        sa.Column("to_status", sa.String(length=16), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column(
            "changed_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "action IN ('CREATED','UPDATED','STARTED','VERIFIED','RESOLVED','CLOSED')",
            name=op.f("ck_ticket_history_action_allowed"),
        ),
        sa.CheckConstraint(
            "from_status IS NULL OR from_status IN ('PENDING', 'IN_PROGRESS', 'RESOLVED', "
            "'CLOSED')",
            name=op.f("ck_ticket_history_from_status_allowed"),
        ),
        sa.CheckConstraint(
            "to_status IN ('PENDING', 'IN_PROGRESS', 'RESOLVED', 'CLOSED')",
            name=op.f("ck_ticket_history_to_status_allowed"),
        ),
        sa.CheckConstraint(
            "char_length(btrim(note)) BETWEEN 1 AND 2000",
            name=op.f("ck_ticket_history_note_length"),
        ),
        sa.CheckConstraint("ticket_version > 0", name=op.f("ck_ticket_history_version_positive")),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_ticket_history_actor_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["tickets.id"],
            name=op.f("fk_ticket_history_ticket_id_tickets"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ticket_history")),
        sa.UniqueConstraint("ticket_id", "ticket_version", name="uq_ticket_history_ticket_version"),
    )


def downgrade() -> None:
    # Manual review and explicit human approval are required before any destructive downgrade.
    op.drop_table("ticket_history")
    op.drop_table("ticket_verifications")
    op.drop_table("tickets")
