"""Real Redis and Celery processes with an explicitly MOCK model/embedding backend."""

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from broker_support import wait_for_worker
from celery import Celery
from sqlalchemy import func, select
from test_agent_checkpoint_postgres import approve
from test_task06_followup_postgres import followup_input, submit

from app.models import DiagnosticReview, DiagnosticRun, DiagnosticTurn, Ticket
from app.tasks.diagnostics import dispatch

pytestmark = [pytest.mark.postgres, pytest.mark.broker]


def test_worker_restart_duplicate_delivery_and_durable_dispatch(diagnostic_db, tmp_path, request):
    broker = os.environ.get("TEST_BROKER_URL")
    if not broker:
        if request.config.getoption("--require-broker"):
            pytest.fail("TEST_BROKER_URL is required")
        pytest.skip("Real Redis/Celery is not configured")
    db = diagnostic_db
    run = db.create()
    environment = {
        **os.environ,
        "DATABASE_URL": db.config.sqlalchemy_url.render_as_string(hide_password=False),
        "DB_SCHEMA": db.config.db_schema,
        "AGENT_CHECKPOINT_SCHEMA": db.config.agent_checkpoint_schema,
        "DIAGNOSTIC_LLM_BACKEND": "mock",
        "DIAGNOSTIC_QUEUE": db.config.diagnostic_queue,
        "DIAGNOSTIC_DISPATCH_ENABLED": "false",
        "CELERY_BROKER_URL": broker,
        "KNOWLEDGE_DISPATCH_ENABLED": "false",
        "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
    }
    app = Celery("diagnostic-broker-test", broker=broker)
    workers = []
    with (tmp_path / "diagnostic-worker.log").open("wb") as log:

        def start():
            node = f"{db.config.diagnostic_queue}_{len(workers)}@{socket.gethostname()}"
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
                    db.config.diagnostic_queue,
                    "-n",
                    node,
                    "--without-gossip",
                    "--without-mingle",
                ],
                env=environment,
                stdout=log,
                stderr=log,
            )
            workers.append(worker)
            wait_for_worker(app, worker, node)
            return worker

        def wait_for(status):
            until = time.monotonic() + 45
            while time.monotonic() < until:
                with db.sessions() as session:
                    current = session.get(DiagnosticRun, run.id)
                    if current.status == status:
                        return
                    assert current.status != "FAILED", current.error_code
                time.sleep(0.2)
            pytest.fail("Diagnostic worker did not reach " + status)

        def send(identifier):
            app.send_task(
                "diagnostics.process",
                args=[identifier],
                queue=db.config.diagnostic_queue,
                retry=False,
            )

        try:
            assert (
                dispatch(
                    db.sessions, lambda _: (_ for _ in ()).throw(ConnectionError()), db.config
                )["sent"]
                == 0
            )
            first = start()
            assert dispatch(db.sessions, send, db.config)["sent"] == 1
            send(str(run.id))
            wait_for("WAITING_REVIEW")
            first.terminate()
            first.wait(timeout=15)
            submit(db, run.id, followup_input(db, run.id))
            start()
            start()
            assert dispatch(db.sessions, send, db.config)["sent"] == 1
            send(str(run.id))
            wait_for("WAITING_REVIEW")
            approve(db, run.id)
            send(str(run.id))
            send(str(run.id))
            wait_for("APPROVED")
            with db.sessions() as session:
                assert session.scalar(select(func.count()).select_from(DiagnosticReview)) == 1
                assert session.scalar(select(func.count()).select_from(DiagnosticTurn)) == 2
                assert session.get(Ticket, run.ticket_id).status == "PENDING"
                assert "MOCK" in session.get(DiagnosticRun, run.id).model_name
        finally:
            for worker in workers:
                if worker.poll() is None:
                    worker.terminate()
                    try:
                        worker.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        worker.kill()
                        worker.wait(timeout=5)
            app.close()
