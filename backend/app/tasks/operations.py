from sqlalchemy import select

from app.core.config import Settings
from app.db.session import create_db_engine, create_session_factory
from app.models import Operation
from app.services.operations import execute, expire
from app.tasks.celery_app import celery_app


@celery_app.task(name="operations.resume")
def resume():
    settings = Settings()
    if not settings.diagnostic_dispatch_enabled:
        return
    engine = create_db_engine(settings)
    try:
        sessions = create_session_factory(engine)
        with sessions.begin() as session:
            expire(session)
            ids = session.scalars(
                select(Operation.operation_id)
                .where(Operation.approval == "APPROVED", Operation.status == "PENDING")
                .order_by(Operation.created_at)
                .limit(50)
            ).all()
        for identifier in ids:
            execute(sessions, identifier, settings)
    finally:
        engine.dispose()
