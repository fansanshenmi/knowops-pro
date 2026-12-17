"""M1 lifecycle checks; no mock test represents a PostgreSQL acceptance."""

import pytest
from sqlalchemy import UniqueConstraint

from app.core.diagnostics import TRANSITIONS, DiagnosticStatus, require_transition
from app.models import DiagnosticReview, DiagnosticRun


@pytest.mark.parametrize("current", list(DiagnosticStatus))
@pytest.mark.parametrize("target", list(DiagnosticStatus))
def test_all_state_pairs(current, target):
    if target in TRANSITIONS.get(current, frozenset()):
        require_transition(current, target)
    else:
        with pytest.raises(ValueError, match="Illegal diagnostic transition"):
            require_transition(current, target)


def test_review_unique_per_run():
    assert any(
        isinstance(c, UniqueConstraint) and {col.name for col in c.columns} == {"run_id"}
        for c in DiagnosticReview.__table__.constraints
    )


def test_diagnostic_foreign_keys_preserve_audit():
    for table in (DiagnosticReview.__table__, DiagnosticRun.__table__):
        assert all(fk.ondelete == "RESTRICT" for fk in table.foreign_keys)
