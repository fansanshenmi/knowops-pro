"""Isolated simulations and durable operation approvals."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0008_operations"
down_revision = "0007_diagnostic_workflow"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "simulation_resources",
        sa.Column("ticket_id", sa.UUID(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("state", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint("version > 0", name=op.f("ck_simulation_resources_version_positive")),
        sa.ForeignKeyConstraint(
            ["ticket_id"], ["tickets.id"], name=op.f("fk_simulation_resources_ticket_id_tickets")
        ),
        sa.PrimaryKeyConstraint("ticket_id", name=op.f("pk_simulation_resources")),
    )
    op.create_table(
        "operations",
        sa.Column("operation_id", sa.Uuid(), nullable=False),
        sa.Column("ticket_id", sa.UUID(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("requested_by", sa.UUID(), nullable=False),
        sa.Column("reviewed_by", sa.UUID(), nullable=True),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("params", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("resource_version", sa.Integer(), nullable=False),
        sa.Column("target", sa.String(), nullable=False),
        sa.Column("risk", sa.String(), nullable=False),
        sa.Column("expected", sa.String(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("before", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "after", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True
        ),
        sa.Column("approval", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("error_code", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(approval IN ('APPROVED','REJECTED')) = (reviewed_by IS NOT NULL)",
            name=op.f("ck_operations_review"),
        ),
        sa.CheckConstraint(
            "approval IN ('PENDING','APPROVED','REJECTED','EXPIRED','CANCELED')",
            name=op.f("ck_operations_approval"),
        ),
        sa.CheckConstraint(
            "kind IN ('RESTART','CLEAR_CACHE','SET_CONFIG')", name=op.f("ck_operations_kind")
        ),
        sa.CheckConstraint(
            "status IN ('PENDING','RUNNING','SUCCESS','FAILED','SKIPPED','UNKNOWN')",
            name=op.f("ck_operations_status"),
        ),
        sa.CheckConstraint(
            "status NOT IN ('SUCCESS','RUNNING') OR approval='APPROVED'",
            name=op.f("ck_operations_approved"),
        ),
        sa.CheckConstraint(
            "reviewed_by IS NULL OR reviewed_by <> requested_by",
            name=op.f("ck_operations_separation"),
        ),
        sa.ForeignKeyConstraint(
            ["requested_by"], ["users.id"], name=op.f("fk_operations_requested_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by"], ["users.id"], name=op.f("fk_operations_reviewed_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["diagnostic_runs.id"], name=op.f("fk_operations_run_id_diagnostic_runs")
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"], ["tickets.id"], name=op.f("fk_operations_ticket_id_tickets")
        ),
        sa.PrimaryKeyConstraint("operation_id", name=op.f("pk_operations")),
    )
    op.create_index(
        "ix_operations_history", "operations", ["ticket_id", "created_at"], unique=False
    )
    op.create_index(
        "ix_operations_queue", "operations", ["status", "approval", "created_at"], unique=False
    )
    op.create_index(
        "uq_operations_active",
        "operations",
        ["ticket_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('PENDING','RUNNING','UNKNOWN')"),
    )


def downgrade():
    raise RuntimeError("Keep operation audit history; restore an approved backup instead")
