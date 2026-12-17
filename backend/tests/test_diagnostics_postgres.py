"""Real PostgreSQL migration/constraint tests, entirely transaction rolled back."""

import importlib.util
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.db.session import create_db_engine
from app.models import Base

pytestmark = pytest.mark.postgres


@pytest.mark.parametrize("existing", [False, True])
def test_full_migration_and_diagnostic_constraints(
    postgres_settings, fixture_password_hash, existing
):
    engine = create_db_engine(postgres_settings)
    schema = "diagnostic_m1_" + uuid4().hex
    try:
        with engine.connect() as conn:
            transaction = conn.begin()
            try:
                # Transactional schema disappears on rollback; no existing schema is removed.
                conn.execute(text(f'CREATE SCHEMA "{schema}"'))
                conn.execute(text(f'SET LOCAL search_path TO "{schema}",public'))
                context = MigrationContext.configure(conn, opts={"target_metadata": Base.metadata})
                directory = Path(__file__).resolve().parents[1] / "alembic" / "versions"
                migrations = []
                for path in sorted(directory.glob("*.py")):
                    spec = importlib.util.spec_from_file_location("migration_under_test", path)
                    module = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(module)
                    migrations.append(module)
                with Operations.context(context):
                    for module in migrations[:6] if existing else migrations:
                        module.upgrade()
                user, ticket, run = uuid4(), uuid4(), uuid4()
                conn.execute(
                    text(
                        "INSERT INTO users(id,username,password_hash,role,is_active) "
                        "VALUES(:id,'diagnostic_m1',:hash,'operator',true)"
                    ),
                    {"id": user, "hash": fixture_password_hash},
                )
                conn.execute(
                    text(
                        "INSERT INTO tickets(id,title,service_name,description,created_by) "
                        "VALUES(:id,'Synthetic','demo','Synthetic failure',:user)"
                    ),
                    {"id": ticket, "user": user},
                )
                conn.execute(
                    text(
                        "INSERT INTO diagnostic_runs(id,ticket_id,ticket_version,requested_by,"
                        "graph_thread_id) VALUES(:id,:ticket,1,:user,:thread)"
                    ),
                    {"id": run, "ticket": ticket, "user": user, "thread": uuid4()},
                )
                if existing:
                    with Operations.context(context):
                        with (
                            pytest.raises(RuntimeError, match="multiple active"),
                            conn.begin_nested(),
                        ):
                            conn.execute(
                                text(
                                    "INSERT INTO diagnostic_runs "
                                    "(id,ticket_id,ticket_version,requested_by,graph_thread_id) "
                                    "VALUES (:id,:ticket,1,:user,:thread)"
                                ),
                                {"id": uuid4(), "ticket": ticket, "user": user, "thread": uuid4()},
                            )
                            migrations[6].upgrade()
                        conn.execute(
                            text("""
                            UPDATE diagnostic_runs
                            SET status='WAITING_REVIEW', result='{"summary":"legacy"}',
                                evidence_snapshot='[{"source":"legacy"}]'
                            WHERE id=:run
                        """),
                            {"run": run},
                        )
                        for migration in migrations[6:]:
                            migration.upgrade()
                    historical = conn.execute(
                        text(
                            "SELECT round_number, result, evidence_snapshot, completed_at "
                            "FROM diagnostic_turns WHERE run_id=:run"
                        ),
                        {"run": run},
                    ).one()
                    assert historical[:3] == (1, {"summary": "legacy"}, [{"source": "legacy"}])
                    assert historical.completed_at is not None
                assert compare_metadata(context, Base.metadata) == []
                for update in (
                    "status='UNKNOWN'",
                    "run_version=0",
                    "status='APPROVED'",
                    "lease_token='00000000-0000-0000-0000-000000000001'",
                ):
                    with pytest.raises(IntegrityError), conn.begin_nested():
                        conn.execute(
                            text(f"UPDATE diagnostic_runs SET {update} WHERE id=:id"), {"id": run}
                        )
                with pytest.raises(IntegrityError) as duplicate, conn.begin_nested():
                    conn.execute(
                        text(
                            "INSERT INTO diagnostic_runs "
                            "(id,ticket_id,ticket_version,requested_by,graph_thread_id) "
                            "VALUES (:id,:ticket,1,:user,:thread)"
                        ),
                        {"id": uuid4(), "ticket": ticket, "user": user, "thread": uuid4()},
                    )
                assert (
                    duplicate.value.orig.diag.constraint_name == "uq_diagnostic_runs_active_ticket"
                )
                insert_review = text(
                    "INSERT INTO diagnostic_reviews(id,run_id,reviewer_id,decision,note,"
                    "expected_run_version,ticket_version_at_review) "
                    "VALUES(:id,:run,:user,:decision,'Synthetic review',1,1)"
                )
                conn.execute(
                    insert_review,
                    {
                        "id": uuid4(),
                        "run": run,
                        "user": user,
                        "decision": "APPROVE",
                    },
                )
                with pytest.raises(IntegrityError), conn.begin_nested():
                    conn.execute(
                        insert_review,
                        {
                            "id": uuid4(),
                            "run": run,
                            "user": user,
                            "decision": "REJECT",
                        },
                    )
                with pytest.raises(IntegrityError), conn.begin_nested():
                    conn.execute(text("DELETE FROM tickets WHERE id=:id"), {"id": ticket})
            finally:
                transaction.rollback()
    finally:
        engine.dispose()
