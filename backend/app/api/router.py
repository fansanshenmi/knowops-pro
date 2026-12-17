from fastapi import APIRouter

from app.api.admin import router as admin_router
from app.api.auth import router as auth_router
from app.api.diagnostics import router as diagnostics_router
from app.api.health import router as health_router
from app.api.knowledge import router as knowledge_router
from app.api.operations import router as operations_router
from app.api.tickets import router as tickets_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(auth_router)
api_router.include_router(admin_router)
api_router.include_router(tickets_router)


api_router.include_router(knowledge_router)
api_router.include_router(diagnostics_router)
api_router.include_router(operations_router)
