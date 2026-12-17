"""Business lifecycle; graph checkpoints are not business audit records."""

from enum import StrEnum


class DiagnosticStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    WAITING_REVIEW = "WAITING_REVIEW"
    FOLLOWUP_PENDING = "FOLLOWUP_PENDING"
    RESUME_PENDING = "RESUME_PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    STALE = "STALE"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    FAILED = "FAILED"


TRANSITIONS = {
    DiagnosticStatus.PENDING: frozenset({DiagnosticStatus.RUNNING, DiagnosticStatus.STALE}),
    DiagnosticStatus.RUNNING: frozenset(
        {
            DiagnosticStatus.WAITING_REVIEW,
            DiagnosticStatus.INSUFFICIENT_EVIDENCE,
            DiagnosticStatus.FAILED,
            DiagnosticStatus.STALE,
        }
    ),
    DiagnosticStatus.WAITING_REVIEW: frozenset(
        {
            DiagnosticStatus.RESUME_PENDING,
            DiagnosticStatus.FOLLOWUP_PENDING,
            DiagnosticStatus.STALE,
        }
    ),
    DiagnosticStatus.FOLLOWUP_PENDING: frozenset(
        {
            DiagnosticStatus.WAITING_REVIEW,
            DiagnosticStatus.STALE,
            DiagnosticStatus.INSUFFICIENT_EVIDENCE,
        }
    ),
    DiagnosticStatus.RESUME_PENDING: frozenset(
        {
            DiagnosticStatus.APPROVED,
            DiagnosticStatus.REJECTED,
            DiagnosticStatus.STALE,
        }
    ),
}

ACTIVE_STATUSES = tuple(sorted(TRANSITIONS))
ACTIVE_PREDICATE = "status IN (" + ",".join(f"'{status}'" for status in ACTIVE_STATUSES) + ")"
ACTIVE_INDEX = "uq_diagnostic_runs_active_ticket"
MAX_ROUNDS = 3


def require_transition(current: str, target: str) -> None:
    """Retries preserve their state; they must not re-enter an earlier lifecycle stage."""
    if target not in TRANSITIONS.get(current, frozenset()):
        raise ValueError("Illegal diagnostic transition")
