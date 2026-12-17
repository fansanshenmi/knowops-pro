import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.errors import register_error_handlers
from app.api.router import api_router
from app.core.config import Settings
from app.core.logging import configure_logging
from app.core.security import dummy_password_hash
from app.db.session import create_db_engine, create_session_factory

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        config = settings if settings is not None else Settings()
        config.require_jwt_secret()
        dummy_password_hash()
        configure_logging(config.log_level)
        engine = create_db_engine(config)
        app.state.settings = config
        app.state.engine = engine
        app.state.session_factory = create_session_factory(engine)
        logger.info("Application started")
        try:
            yield
        finally:
            engine.dispose()
            logger.info("Database connection pool disposed")

    app = FastAPI(title="KnowOps Pro", version="0.1.0", lifespan=lifespan)
    from app.knowledge.upload_limit import UploadLimit

    app.add_middleware(
        UploadLimit, maximum=settings.knowledge_max_file_bytes if settings else 5242880
    )
    register_error_handlers(app)
    app.include_router(api_router)
    return app


# Configuration is evaluated during lifespan, not while importing this module.
app = create_app()
