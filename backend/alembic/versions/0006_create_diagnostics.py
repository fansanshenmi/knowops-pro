"""Add diagnostic business records; checkpoint DDL is managed separately."""

from alembic import op

revision = "0006_create_diagnostics"
down_revision = "0005_embedding_api_1024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
CREATE TABLE diagnostic_runs (
	id UUID NOT NULL,
	ticket_id UUID NOT NULL,
	ticket_version INTEGER NOT NULL,
	requested_by UUID NOT NULL,
	status VARCHAR(32) DEFAULT 'PENDING' NOT NULL,
	run_version INTEGER DEFAULT 1 NOT NULL,
	graph_thread_id UUID NOT NULL,
	model_name VARCHAR(200),
	model_config_version VARCHAR(100),
	evidence_snapshot JSONB DEFAULT '[]'::jsonb NOT NULL,
	result JSONB,
	error_code VARCHAR(64),
	attempt_count INTEGER DEFAULT 0 NOT NULL,
	lease_token UUID,
	lease_until TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	started_at TIMESTAMP WITH TIME ZONE,
	completed_at TIMESTAMP WITH TIME ZONE,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_diagnostic_runs PRIMARY KEY (id),
        CONSTRAINT ck_diagnostic_runs_status_allowed CHECK (status IN
('PENDING','RUNNING','WAITING_REVIEW','RESUME_PENDING','APPROVED','REJECTED','STALE','INSUFFICIENT_EVIDENCE','FAILED')),
	CONSTRAINT ck_diagnostic_runs_versions_positive CHECK (ticket_version > 0 AND run_version > 0),
	CONSTRAINT ck_diagnostic_runs_attempts_nonnegative CHECK (attempt_count >= 0),
	CONSTRAINT ck_diagnostic_runs_lease_paired CHECK (
        (lease_token IS NULL) = (lease_until IS NULL)),
        CONSTRAINT ck_diagnostic_runs_review_evidence CHECK (status NOT IN
('WAITING_REVIEW','RESUME_PENDING','APPROVED','REJECTED') OR (result IS NOT NULL AND
jsonb_typeof(result) = 'object' AND jsonb_array_length(evidence_snapshot) > 0)),
	CONSTRAINT ck_diagnostic_runs_evidence_array CHECK (jsonb_typeof(evidence_snapshot) = 'array'),
        CONSTRAINT ck_diagnostic_runs_terminal_timestamp CHECK ((status IN
('APPROVED','REJECTED','STALE','INSUFFICIENT_EVIDENCE','FAILED')) = (completed_at IS NOT NULL)),
	CONSTRAINT uq_diagnostic_runs_graph_thread_id UNIQUE (graph_thread_id),
        CONSTRAINT fk_diagnostic_runs_ticket_id_tickets FOREIGN KEY(ticket_id) REFERENCES
tickets (id) ON DELETE RESTRICT,
        CONSTRAINT fk_diagnostic_runs_requested_by_users FOREIGN KEY(requested_by) REFERENCES
users (id) ON DELETE RESTRICT
)
    """)
    op.execute("CREATE INDEX ix_diagnostic_runs_dispatch ON diagnostic_runs (status, lease_until)")
    op.execute(
        "CREATE INDEX ix_diagnostic_runs_ticket_created ON diagnostic_runs (ticket_id, created_at)"
    )
    op.execute("""
CREATE TABLE diagnostic_reviews (
	id UUID NOT NULL,
	run_id UUID NOT NULL,
	reviewer_id UUID NOT NULL,
	decision VARCHAR(16) NOT NULL,
	note TEXT NOT NULL,
	expected_run_version INTEGER NOT NULL,
	ticket_version_at_review INTEGER NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_diagnostic_reviews PRIMARY KEY (id),
	CONSTRAINT uq_diagnostic_reviews_run_id UNIQUE (run_id),
	CONSTRAINT ck_diagnostic_reviews_decision_allowed CHECK (decision IN ('APPROVE','REJECT')),
        CONSTRAINT ck_diagnostic_reviews_versions_positive CHECK (expected_run_version > 0 AND
ticket_version_at_review > 0),
	CONSTRAINT ck_diagnostic_reviews_note_length CHECK (char_length(note) <= 2000),
        CONSTRAINT fk_diagnostic_reviews_run_id_diagnostic_runs FOREIGN KEY(run_id) REFERENCES
diagnostic_runs (id) ON DELETE RESTRICT,
        CONSTRAINT fk_diagnostic_reviews_reviewer_id_users FOREIGN KEY(reviewer_id) REFERENCES
users (id) ON DELETE RESTRICT
)
    """)


def downgrade() -> None:
    # Destructive rollback requires separate human approval.
    op.drop_table("diagnostic_reviews")
    op.drop_table("diagnostic_runs")
