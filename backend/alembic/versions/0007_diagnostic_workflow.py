"""Enforce one active diagnosis per ticket."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0007_diagnostic_workflow"
down_revision = "0006_create_diagnostics"
branch_labels = None
depends_on = None

ACTIVE = "status IN ('FOLLOWUP_PENDING','PENDING','RESUME_PENDING','RUNNING','WAITING_REVIEW')"
TERMINAL = "('APPROVED','REJECTED','STALE','INSUFFICIENT_EVIDENCE','FAILED')"


def upgrade() -> None:
    op.execute("LOCK TABLE tickets IN SHARE MODE")
    op.execute("LOCK TABLE diagnostic_runs IN SHARE ROW EXCLUSIVE MODE")
    duplicate = (
        op.get_bind()
        .execute(
            sa.text(
                f"SELECT 1 FROM diagnostic_runs WHERE {ACTIVE} "
                "GROUP BY ticket_id HAVING count(*) > 1 LIMIT 1"
            )
        )
        .scalar()
    )
    if duplicate:
        raise RuntimeError("Task06 migration stopped: tickets with multiple active diagnoses")
    op.drop_constraint(op.f("ck_diagnostic_runs_status_allowed"), "diagnostic_runs", type_="check")
    op.create_check_constraint(
        op.f("ck_diagnostic_runs_status_allowed"),
        "diagnostic_runs",
        f"({ACTIVE}) OR status IN {TERMINAL}",
    )
    op.create_index(
        "uq_diagnostic_runs_active_ticket",
        "diagnostic_runs",
        ["ticket_id"],
        unique=True,
        postgresql_where=sa.text(ACTIVE),
    )
    op.create_table(
        "diagnostic_turns",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "run_id",
            sa.Uuid(),
            sa.ForeignKey("diagnostic_runs.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("round_number", sa.Integer(), nullable=False),
        sa.Column("followup_request_id", sa.Uuid()),
        sa.Column("approved_followup_key", sa.String(64)),
        sa.Column("expected_run_version", sa.Integer()),
        sa.Column("ticket_version", sa.Integer(), nullable=False),
        sa.Column(
            "evidence_snapshot", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")
        ),
        sa.Column("result", JSONB),
        sa.Column("error_code", sa.String(64)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("run_id", "round_number", name="uq_diagnostic_turns_round"),
        sa.UniqueConstraint("run_id", "followup_request_id", name="uq_diagnostic_turns_request"),
        sa.CheckConstraint(
            "round_number BETWEEN 1 AND 3", name=op.f("ck_diagnostic_turns_round_bounds")
        ),
        sa.CheckConstraint(
            "(round_number = 1 AND followup_request_id IS NULL AND approved_followup_key IS NULL "
            "AND expected_run_version IS NULL) OR "
            "(round_number > 1 AND followup_request_id IS NOT NULL "
            "AND approved_followup_key IS NOT NULL AND expected_run_version IS NOT NULL "
            "AND expected_run_version > 0)",
            name=op.f("ck_diagnostic_turns_followup_fields"),
        ),
        sa.CheckConstraint(
            "ticket_version > 0", name=op.f("ck_diagnostic_turns_ticket_version_positive")
        ),
    )
    op.execute("""
        INSERT INTO diagnostic_turns
            (id, run_id, round_number, ticket_version, evidence_snapshot, result,
             error_code, created_at, completed_at)
        SELECT id, id, 1, ticket_version, evidence_snapshot, result, error_code, created_at,
               CASE WHEN jsonb_typeof(result) = 'object' THEN updated_at ELSE completed_at END
        FROM diagnostic_runs
    """)
    # Preserve prior drafts and close only demonstrably invalid active runs.
    op.execute(f"""
        WITH invalidated AS (
            UPDATE diagnostic_runs AS run
            SET status='STALE', run_version=run.run_version+1, completed_at=now(),
                updated_at=now(), lease_token=NULL, lease_until=NULL, error_code='TICKET_STALE'
            FROM tickets AS ticket
            WHERE run.ticket_id=ticket.id AND run.{ACTIVE}
              AND (ticket.status='CLOSED' OR ticket.version<>run.ticket_version)
            RETURNING run.id
        )
        UPDATE diagnostic_turns
        SET completed_at=now(), error_code='TICKET_STALE'
        WHERE completed_at IS NULL AND run_id IN (SELECT id FROM invalidated)
    """)


def downgrade() -> None:
    raise RuntimeError("Task06 downgrade requires an audit-preserving migration plan")
