"""Independent diagnostic intent and immutable final review identity."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.diagnostics import ACTIVE_INDEX, ACTIVE_PREDICATE
from app.db.base import Base


class DiagnosticRun(Base):
    __tablename__ = "diagnostic_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING','RUNNING','WAITING_REVIEW','FOLLOWUP_PENDING','RESUME_PENDING',"
            "'APPROVED','REJECTED','STALE','INSUFFICIENT_EVIDENCE','FAILED')",
            name="status_allowed",
        ),
        CheckConstraint("ticket_version > 0 AND run_version > 0", name="versions_positive"),
        CheckConstraint("attempt_count >= 0", name="attempts_nonnegative"),
        CheckConstraint("(lease_token IS NULL) = (lease_until IS NULL)", name="lease_paired"),
        CheckConstraint(
            "status NOT IN ('WAITING_REVIEW','RESUME_PENDING','APPROVED','REJECTED') "
            "OR (result IS NOT NULL AND jsonb_typeof(result) = 'object' "
            "AND jsonb_array_length(evidence_snapshot) > 0)",
            name="review_evidence",
        ),
        CheckConstraint("jsonb_typeof(evidence_snapshot) = 'array'", name="evidence_array"),
        CheckConstraint(
            "(status IN ('APPROVED','REJECTED','STALE','INSUFFICIENT_EVIDENCE','FAILED')) "
            "= (completed_at IS NOT NULL)",
            name="terminal_timestamp",
        ),
        UniqueConstraint("graph_thread_id", name="uq_diagnostic_runs_graph_thread_id"),
        Index("ix_diagnostic_runs_ticket_created", "ticket_id", "created_at"),
        Index("ix_diagnostic_runs_dispatch", "status", "lease_until"),
        Index(ACTIVE_INDEX, "ticket_id", unique=True, postgresql_where=text(ACTIVE_PREDICATE)),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    ticket_id: Mapped[UUID] = mapped_column(ForeignKey("tickets.id", ondelete="RESTRICT"))
    ticket_version: Mapped[int] = mapped_column(Integer)
    requested_by: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    status: Mapped[str] = mapped_column(String(32), server_default="PENDING")
    run_version: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    graph_thread_id: Mapped[UUID] = mapped_column(default=uuid4)
    model_name: Mapped[str | None] = mapped_column(String(200))
    model_config_version: Mapped[str | None] = mapped_column(String(100))
    evidence_snapshot: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    result: Mapped[dict | None] = mapped_column(JSONB)
    error_code: Mapped[str | None] = mapped_column(String(64))
    attempt_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    lease_token: Mapped[UUID | None] = mapped_column()
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class DiagnosticReview(Base):
    __tablename__ = "diagnostic_reviews"
    __table_args__ = (
        UniqueConstraint("run_id", name="uq_diagnostic_reviews_run_id"),
        CheckConstraint("decision IN ('APPROVE','REJECT')", name="decision_allowed"),
        CheckConstraint(
            "expected_run_version > 0 AND ticket_version_at_review > 0", name="versions_positive"
        ),
        CheckConstraint("char_length(note) <= 2000", name="note_length"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("diagnostic_runs.id", ondelete="RESTRICT"))
    reviewer_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    decision: Mapped[str] = mapped_column(String(16))
    note: Mapped[str] = mapped_column(Text)
    expected_run_version: Mapped[int] = mapped_column(Integer)
    ticket_version_at_review: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DiagnosticTurn(Base):
    __tablename__ = "diagnostic_turns"
    __table_args__ = (
        UniqueConstraint("run_id", "round_number", name="uq_diagnostic_turns_round"),
        UniqueConstraint("run_id", "followup_request_id", name="uq_diagnostic_turns_request"),
        CheckConstraint("round_number BETWEEN 1 AND 3", name="round_bounds"),
        CheckConstraint(
            "(round_number = 1 AND followup_request_id IS NULL AND approved_followup_key IS NULL "
            "AND expected_run_version IS NULL) OR "
            "(round_number > 1 AND followup_request_id IS NOT NULL "
            "AND approved_followup_key IS NOT NULL AND expected_run_version IS NOT NULL "
            "AND expected_run_version > 0)",
            name="followup_fields",
        ),
        CheckConstraint("ticket_version > 0", name="ticket_version_positive"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("diagnostic_runs.id", ondelete="RESTRICT"))
    round_number: Mapped[int]
    followup_request_id: Mapped[UUID | None]
    approved_followup_key: Mapped[str | None] = mapped_column(String(64))
    expected_run_version: Mapped[int | None]
    ticket_version: Mapped[int]
    evidence_snapshot: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    result: Mapped[dict | None] = mapped_column(JSONB)
    error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
