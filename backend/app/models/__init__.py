"""Register ORM models so Alembic can discover their metadata."""

from app.db.base import Base
from app.models.diagnostic import DiagnosticReview, DiagnosticRun, DiagnosticTurn
from app.models.knowledge import BackgroundJob, KnowledgeChunk, KnowledgeDocument, KnowledgeVersion
from app.models.operation import Operation, Resource
from app.models.ticket import Ticket, TicketHistory, TicketVerification
from app.models.user import User

__all__ = ["Base", "User", "Ticket", "TicketHistory", "TicketVerification"]


__all__ += ["BackgroundJob", "KnowledgeChunk", "KnowledgeDocument", "KnowledgeVersion"]
__all__ += ["DiagnosticRun", "DiagnosticReview", "DiagnosticTurn"]
__all__ += ["Operation", "Resource"]
