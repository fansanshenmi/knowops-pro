from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Resource(Base):
    __tablename__ = "simulation_resources"
    __table_args__ = (CheckConstraint("version > 0", name="version_positive"),)
    ticket_id: Mapped[UUID] = mapped_column(ForeignKey("tickets.id"), primary_key=True)
    version: Mapped[int]
    state: Mapped[dict] = mapped_column(JSONB)


class Operation(Base):
    __tablename__ = "operations"
    __table_args__ = (
        CheckConstraint("reviewed_by IS NULL OR reviewed_by <> requested_by", name="separation"),
        CheckConstraint("kind IN ('RESTART','CLEAR_CACHE','SET_CONFIG')", name="kind"),
        CheckConstraint(
            "approval IN ('PENDING','APPROVED','REJECTED','EXPIRED','CANCELED')", name="approval"
        ),
        CheckConstraint(
            "status IN ('PENDING','RUNNING','SUCCESS','FAILED','SKIPPED','UNKNOWN')", name="status"
        ),
        CheckConstraint(
            "status NOT IN ('SUCCESS','RUNNING') OR approval='APPROVED'", name="approved"
        ),
        CheckConstraint(
            "(approval IN ('APPROVED','REJECTED')) = (reviewed_by IS NOT NULL)", name="review"
        ),
        Index(
            "uq_operations_active",
            "ticket_id",
            unique=True,
            postgresql_where=text("status IN ('PENDING','RUNNING','UNKNOWN')"),
        ),
        Index("ix_operations_queue", "status", "approval", "created_at"),
        Index("ix_operations_history", "ticket_id", "created_at"),
    )
    operation_id: Mapped[UUID] = mapped_column(primary_key=True)
    ticket_id: Mapped[UUID] = mapped_column(ForeignKey("tickets.id"))
    run_id: Mapped[UUID] = mapped_column(ForeignKey("diagnostic_runs.id"))
    requested_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    reviewed_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    kind: Mapped[str] = mapped_column(String(16))
    params: Mapped[dict] = mapped_column(JSONB)
    resource_version: Mapped[int]
    target: Mapped[str]
    risk: Mapped[str]
    expected: Mapped[str]
    reason: Mapped[str] = mapped_column(Text)
    evidence: Mapped[dict] = mapped_column(JSONB)
    before: Mapped[dict] = mapped_column(JSONB)
    after: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    approval: Mapped[str] = mapped_column(String(16), default="PENDING")
    status: Mapped[str] = mapped_column(String(16), default="PENDING")
    comment: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
