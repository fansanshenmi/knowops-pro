"""Real Redis and independent Celery processes; no eager mode or broker mocks."""

import os
import socket
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from io import BytesIO
from uuid import UUID, uuid4

import pytest
from broker_support import wait_for_worker
from fastapi import UploadFile
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.orm import sessionmaker

from app.db.session import create_db_engine
from app.knowledge.storage import FileStore
from app.models import Base, User
from app.models.knowledge import BackgroundJob, KnowledgeChunk
from app.services.knowledge import add_version
from app.tasks.jobs import dispatch

pytestmark = [pytest.mark.postgres, pytest.mark.broker]


@pytest.fixture
def live_jobs(postgres_settings, fixture_password_hash, tmp_path, request):
    broker = os.environ.get("TEST_BROKER_URL")
    if not broker:
        if request.config.getoption("--require-broker"):
            pytest.fail("TEST_BROKER_URL is required")
        pytest.skip("Real Redis/Celery integration not configured")
    import redis
    from celery import Celery

    assert redis.Redis.from_url(broker, socket_timeout=2).ping()
    schema = "m2_" + uuid4().hex
    base = create_db_engine(postgres_settings)
    with base.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    config = postgres_settings.model_copy(
        update={
            "db_schema": schema,
            "knowledge_queue": schema,
            "knowledge_storage_path": tmp_path,
            "celery_broker_url": SecretStr(broker),
            "knowledge_embedding_backend": "test",
        }
    )
    engine = create_db_engine(config)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    workers = []
    log = (tmp_path / "worker.log").open("wb")
    environment = {
        **os.environ,
        "OPENBLAS_NUM_THREADS": "1",
        "OMP_NUM_THREADS": "1",
        "DATABASE_URL": config.sqlalchemy_url.render_as_string(hide_password=False),
        "DB_SCHEMA": schema,
        "KNOWLEDGE_QUEUE": schema,
        "CELERY_BROKER_URL": broker,
        "KNOWLEDGE_STORAGE_PATH": str(tmp_path),
        "KNOWLEDGE_EMBEDDING_BACKEND": "test",
        "PYTHONPATH": str(__import__("pathlib").Path(__file__).resolve().parents[1]),
    }
    app = Celery("broker-test", broker=broker)
    app.conf.update(task_serializer="json", accept_content=["json"], broker_connection_timeout=2)
    try:
        Base.metadata.create_all(engine.execution_options(schema_translate_map={None: schema}))
        user = uuid4()
        with sessions.begin() as session:
            session.add(
                User(
                    id=user,
                    username="synthetic_broker_admin",
                    role="admin",
                    password_hash=fixture_password_hash,
                    is_active=True,
                )
            )
        for index in range(2):
            node = f"{schema}_{index}@{socket.gethostname()}"
            worker = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "celery",
                    "-A",
                    "app.tasks.celery_app:celery_app",
                    "worker",
                    "--pool=solo",
                    "--concurrency=1",
                    "--loglevel=WARNING",
                    "-Q",
                    schema,
                    "-n",
                    node,
                    "--without-gossip",
                    "--without-mingle",
                ],
                env=environment,
                stdout=log,
                stderr=log,
            )
            workers.append((worker, node))
        for worker, node in workers:
            wait_for_worker(app, worker, node)

        def create(content=b"synthetic knowledge source"):
            stored = FileStore(tmp_path).save(
                UploadFile(filename="source.txt", file=BytesIO(content))
            )
            with sessions() as session:
                return add_version(
                    session, user, stored, FileStore(tmp_path), title="Synthetic only"
                )

        def send(identifier):
            app.send_task(
                "knowledge.process",
                args=[identifier],
                task_id=identifier,
                queue=schema,
                retry=False,
            )

        yield config, sessions, create, send, environment
    finally:
        for worker, _ in workers:
            worker.terminate()
        for worker, _ in workers:
            try:
                worker.wait(timeout=10)
            except subprocess.TimeoutExpired:
                worker.kill()
                worker.wait(timeout=5)
        log.close()
        app.close()
        engine.dispose()
        # Only this test's randomly named schema is removed, never pre-existing tables.
        with base.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        base.dispose()


def wait_for_job(sessions, identifier, status="SUCCEEDED"):
    deadline = time.monotonic() + 35
    while time.monotonic() < deadline:
        with sessions() as session:
            row = session.get(BackgroundJob, UUID(str(identifier)))
            if row.status in {"SUCCEEDED", "FAILED"}:
                assert row.status == status, f"Unexpected terminal job code: {row.last_error_code}"
                return row.attempt_count
        time.sleep(0.1)
    pytest.fail("Real Celery job did not reach terminal state")


def test_real_delivery_duplicate_two_workers(live_jobs):
    config, sessions, create, send, _ = live_jobs
    data = create()
    assert dispatch(sessions, send, config)["sent"] == 1
    send(data["job_id"])
    send(data["job_id"])
    assert wait_for_job(sessions, data["job_id"]) == 1
    with sessions() as session:
        assert len(session.scalars(select(KnowledgeChunk)).all()) == 1


def test_real_broker_unreachable_and_compensation(live_jobs):
    from celery import Celery

    config, sessions, create, send, _ = live_jobs
    data = create()
    down = Celery("unreachable-test", broker="redis://127.0.0.1:1/0")
    down.conf.broker_transport_options = {"socket_connect_timeout": 1, "socket_timeout": 1}
    try:

        def unavailable(identifier):
            # Environment broker overrides constructor values; pin this outage connection.
            with down.connection_for_write(url="redis://127.0.0.1:1/0") as connection:
                down.send_task(
                    "knowledge.process", args=[identifier], retry=False, connection=connection
                )

        assert dispatch(sessions, unavailable, config) == {"selected": 1, "sent": 0}
    finally:
        down.close()
    with sessions.begin() as session:
        job = session.get(BackgroundJob, UUID(str(data["job_id"])))
        assert job.status == "DISPATCHED"
        job.next_retry_at = datetime.now(UTC) - timedelta(seconds=1)
    assert dispatch(sessions, send, config)["sent"] == 1
    assert wait_for_job(sessions, data["job_id"]) == 1


def test_real_claim_process_crash_then_recover(live_jobs):
    config, sessions, create, send, environment = live_jobs
    data = create()
    code = (
        "import os;from uuid import UUID;from app.core.config import Settings;"
        "from app.db.session import create_db_engine,create_session_factory;"
        "from app.tasks.jobs import claim_job; c=Settings();e=create_db_engine(c);"
        f"assert claim_job(create_session_factory(e),UUID('{data['job_id']}'),c);os._exit(23)"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], env=environment, capture_output=True, timeout=45
    )
    assert result.returncode == 23
    with sessions.begin() as session:
        job = session.get(BackgroundJob, UUID(str(data["job_id"])))
        assert job.status == "RUNNING"
        old = job.lease_token
        # Controlled clock boundary: make the crashed holder's lease expired.
        job.lease_until = datetime.now(UTC) - timedelta(seconds=1)
    assert dispatch(sessions, send, config)["sent"] == 1
    assert wait_for_job(sessions, data["job_id"]) == 2
    with sessions() as session:
        job = session.get(BackgroundJob, UUID(str(data["job_id"])))
        assert job.lease_token != old


def test_real_parser_failure(live_jobs):
    config, sessions, create, send, _ = live_jobs
    data = create(b" \n ")
    dispatch(sessions, send, config)
    assert wait_for_job(sessions, data["job_id"], "FAILED") == 1
