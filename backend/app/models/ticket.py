from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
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
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

STATUS_VALUES = "'PENDING', 'IN_PROGRESS', 'RESOLVED', 'CLOSED'"


class Ticket(Base):
    __tablename__ = "tickets"
    __table_args__ = (
        CheckConstraint(f"status IN ({STATUS_VALUES})", name="status_allowed"),
        CheckConstraint("severity IN ('LOW','MEDIUM','HIGH','CRITICAL')", name="severity_allowed"),
        CheckConstraint("version > 0", name="version_positive"),
        CheckConstraint("char_length(btrim(title)) BETWEEN 1 AND 200", name="title_length"),
        CheckConstraint(
            "char_length(btrim(service_name)) BETWEEN 1 AND 100", name="service_length"
        ),
        CheckConstraint(
            "char_length(btrim(description)) BETWEEN 1 AND 10000", name="description_length"
        ),
        CheckConstraint("logs IS NULL OR char_length(logs) <= 20000", name="logs_length"),
        CheckConstraint(
            "(status IN ('PENDING','IN_PROGRESS') AND resolved_by IS NULL AND resolved_at "
            "IS NULL AND closed_at IS NULL) OR "
            "(status='RESOLVED' AND resolved_by IS NOT NULL AND resolved_at IS NOT NULL "
            "AND closed_at IS NULL) OR "
            "(status='CLOSED' AND resolved_by IS NOT NULL AND resolved_at IS NOT NULL AND "
            "closed_at IS NOT NULL)",
            name="resolution_fields",
        ),
        Index("ix_tickets_created_by_created_at", "created_by", "created_at"),
        Index("ix_tickets_status_created_at", "status", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    service_name: Mapped[str] = mapped_column(String(100), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, server_default="MEDIUM")
    description: Mapped[str] = mapped_column(Text, nullable=False)
    logs: Mapped[str | None] = mapped_column(Text)
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="PENDING")
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    resolved_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class TicketVerification(Base):
    __tablename__ = "ticket_verifications"
    __table_args__ = (
        UniqueConstraint(
            "ticket_id", "ticket_version", name="uq_ticket_verifications_ticket_version"
        ),
        CheckConstraint("ticket_version > 0", name="version_positive"),
        CheckConstraint("char_length(btrim(summary)) BETWEEN 1 AND 2000", name="summary_length"),
        CheckConstraint("details IS NULL OR char_length(details) <= 10000", name="details_length"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    ticket_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("tickets.id", ondelete="RESTRICT"), nullable=False
    )
    recorded_by: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    ticket_version: Mapped[int] = mapped_column(Integer, nullable=False)
    is_successful: Mapped[bool] = mapped_column(Boolean, nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class TicketHistory(Base):
    __tablename__ = "ticket_history"
    __table_args__ = (
        UniqueConstraint("ticket_id", "ticket_version", name="uq_ticket_history_ticket_version"),
        CheckConstraint("ticket_version > 0", name="version_positive"),
        CheckConstraint(
            "action IN ('CREATED','UPDATED','STARTED','VERIFIED','RESOLVED','CLOSED')",
            name="action_allowed",
        ),
        CheckConstraint(
            f"from_status IS NULL OR from_status IN ({STATUS_VALUES})", name="from_status_allowed"
        ),
        CheckConstraint(f"to_status IN ({STATUS_VALUES})", name="to_status_allowed"),
        CheckConstraint("char_length(btrim(note)) BETWEEN 1 AND 2000", name="note_length"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    ticket_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("tickets.id", ondelete="RESTRICT"), nullable=False
    )
    actor_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    ticket_version: Mapped[int] = mapped_column(Integer, nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(16))
    to_status: Mapped[str] = mapped_column(String(16), nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False)
    changed_fields: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
