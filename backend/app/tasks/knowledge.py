"""Each task owns its engine/sessions; CPU/network work happens outside transactions."""

import hashlib
import logging
from threading import Event, Thread
from uuid import UUID

from app.core.config import Settings
from app.db.session import create_db_engine, create_session_factory
from app.knowledge.embedding import PIPELINE, ApiEmbedding, EmbeddingFailure
from app.knowledge.parsing import ParseFailure, chunks, parse_isolated
from app.knowledge.storage import FileStore
from app.tasks.celery_app import celery_app
from app.tasks.jobs import claim_job, dispatch, fail, publish, renew

logger = logging.getLogger(__name__)


def execute(identifier, sessions, config, embed=None):
    claim = claim_job(sessions, UUID(str(identifier)), config)
    if claim is None:
        return "NOT_CLAIMED"
    stop = Event()

    def heartbeat():
        while not stop.wait(config.knowledge_lease_seconds / 3):
            try:
                if not renew(sessions, claim, config):
                    return
            except Exception:
                return

    thread = Thread(target=heartbeat, daemon=True)
    thread.start()
    try:
        path = FileStore(config.knowledge_storage_path).path(claim.storage_key)
        with path.open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        if digest != claim.sha256:
            raise ParseFailure("SOURCE_HASH_MISMATCH")
        parsed = parse_isolated(path, claim.mime)
        pieces = chunks(parsed)
        if embed is None and config.knowledge_embedding_backend == "api":
            adapter = ApiEmbedding(config)
            texts = [
                (" > ".join(p.headings) + "\n" if p.headings else "") + p.content for p in pieces
            ]
            vectors = adapter.encode(texts, source_hash=claim.sha256)
            model, pipeline = config.embedding_model, PIPELINE
        elif embed is None:
            if config.knowledge_embedding_backend != "test":
                raise ParseFailure("EMBEDDING_NOT_CONFIGURED")
            # Explicit nonsemantic fixture backend, strictly restricted to _test databases.
            if not config.sqlalchemy_url.database.endswith("_test"):
                raise ParseFailure("TEST_BACKEND_FORBIDDEN")
            vectors = [[1.0] + [0.0] * 1023 for _ in pieces]
            model, pipeline = "test-nonsemantic-v1", "test-parse-v1"
        else:
            vectors, model, pipeline = embed(pieces, claim.sha256)
        return (
            "PUBLISHED" if publish(sessions, claim, pieces, vectors, model, pipeline) else "FENCED"
        )
    except FileNotFoundError:
        fail(sessions, claim, config, "SOURCE_MISSING")
    except EmbeddingFailure as error:
        fail(sessions, claim, config, str(error), transient=error.retryable)
    except ParseFailure as error:
        fail(sessions, claim, config, str(error))
    except Exception as error:
        logger.warning("Knowledge task failed: %s", type(error).__name__)
        fail(sessions, claim, config, "PROCESSING_TEMPORARY", transient=True)
    finally:
        stop.set()
        thread.join(timeout=5)
    return "FAILED_OR_RETRY"


@celery_app.task(name="knowledge.process")
def process(identifier):
    config = Settings()
    engine = create_db_engine(config)
    try:
        return execute(identifier, create_session_factory(engine), config)
    finally:
        engine.dispose()


def dispatch_now(config: Settings):
    engine = create_db_engine(config)
    try:
        with celery_app.connection_for_write(
            url=config.celery_broker_url.get_secret_value()
        ) as connection:

            def send(identifier):
                celery_app.send_task(
                    "knowledge.process",
                    args=[identifier],
                    task_id=identifier,
                    connection=connection,
                    retry=False,
                    queue=config.knowledge_queue,
                )

            return dispatch(create_session_factory(engine), send, config)
    except Exception as error:
        logger.warning("Dispatch deferred: %s", type(error).__name__)
        return {"selected": 0, "sent": 0}
    finally:
        engine.dispose()


@celery_app.task(name="knowledge.dispatch")
def dispatch_due():
    return dispatch_now(Settings())
