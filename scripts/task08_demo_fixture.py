"""Seed only the fresh Task08 demo database, using the existing synthetic registry."""

import argparse
import sys
from pathlib import Path

from fastapi import UploadFile
from sqlalchemy import func, select

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.agent.synthetic import CASES, FIELDS, ROOT  # noqa: E402
from app.core.config import Settings  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.db.session import create_db_engine, create_session_factory  # noqa: E402
from app.knowledge.embedding import PIPELINE  # noqa: E402
from app.knowledge.storage import FileStore  # noqa: E402
from app.models import DiagnosticReview, DiagnosticRun, DiagnosticTurn, User  # noqa: E402
from app.schemas.tickets import CreateTicket  # noqa: E402
from app.services import knowledge, tickets  # noqa: E402
from app.tasks.knowledge import execute  # noqa: E402


def seed(sessions, config, password, reviewer_password=None):
    with sessions.begin() as session:
        if session.scalar(select(func.count()).select_from(User)):
            raise SystemExit("Task08 seed requires a new empty database")
        operator = User(
            username="task08_demo",
            role="operator",
            is_active=True,
            password_hash=hash_password(password),
        )
        session.add(operator)
        if reviewer_password:
            session.add(
                User(
                    username="scenario_reviewer",
                    role="reviewer",
                    is_active=True,
                    password_hash=hash_password(reviewer_password),
                )
            )
        session.flush()
        owner = operator.id
    store = FileStore(config.knowledge_storage_path)

    def mock_vectors(pieces, _):
        return [[1.0] + [0.0] * 1023 for _ in pieces], config.embedding_model, PIPELINE

    for name in ("pool", "cache", "stall") if reviewer_password else ("pool", "cache"):
        case = CASES[name]
        with (ROOT / case["source"]).open("rb") as source:
            stored = store.save(UploadFile(file=source, filename=case["source"]))
        with sessions() as session:
            job = knowledge.add_version(session, owner, stored, store, title="Synthetic " + name)
            if not reviewer_password:
                tickets.create_ticket(
                    session, session.get(User, owner), CreateTicket(**{k: case[k] for k in FIELDS})
                )
        assert execute(job["job_id"], sessions, config, embed=mock_vectors) == "PUBLISHED"
    print("TASK08_SYNTHETIC_FIXTURES_READY")


def audit(sessions):
    with sessions() as session:
        rows = session.execute(
            select(DiagnosticRun.status, DiagnosticReview.decision, func.count(DiagnosticTurn.id))
            .join(DiagnosticReview, DiagnosticReview.run_id == DiagnosticRun.id)
            .join(DiagnosticTurn, DiagnosticTurn.run_id == DiagnosticRun.id)
            .where(DiagnosticTurn.completed_at.is_not(None))
            .group_by(DiagnosticRun.id, DiagnosticRun.status, DiagnosticReview.decision)
        ).all()
    assert sorted(rows) == [("APPROVED", "APPROVE", 3), ("REJECTED", "REJECT", 3)]
    for status, decision, rounds in sorted(rows):
        print(f"{status} {decision} completed_rounds={rounds}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--password-file", type=Path)
    mode.add_argument("--audit", action="store_true")
    parser.add_argument("--reviewer-file", type=Path)
    args = parser.parse_args()
    config = Settings(_env_file=None)
    if (
        config.sqlalchemy_url.database != "knowops_test"
        or config.diagnostic_llm_backend != "mock"
        or config.agent_checkpoint_schema != "task08_checkpoint"
    ):
        parser.error("Requires the dedicated Task08 Mock database and checkpoint")
    engine = create_db_engine(config)
    try:
        sessions = create_session_factory(engine)
        if args.audit:
            audit(sessions)
        else:
            seed(
                sessions,
                config,
                args.password_file.read_text(encoding="utf-8").strip(),
                args.reviewer_file.read_text(encoding="utf-8").strip()
                if args.reviewer_file
                else None,
            )
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
