"""Root v1 API router aggregating versioned endpoints."""

from fastapi import APIRouter

from app.api.v1.auth import router as auth_router
from app.api.v1.chat import router as chat_router
from app.api.v1.graph import router as graph_router
from app.api.v1.health import router as health_router
from app.api.v1.impact import router as impact_router
from app.api.v1.indexing import router as indexing_router
from app.api.v1.jobs import router as jobs_router
from app.api.v1.parsing import router as parsing_router
from app.api.v1.repos import router as repos_router
from app.api.v1.workspaces import router as workspaces_router

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(health_router)
api_v1_router.include_router(auth_router)
api_v1_router.include_router(workspaces_router)
api_v1_router.include_router(repos_router)
api_v1_router.include_router(parsing_router)
api_v1_router.include_router(indexing_router)
api_v1_router.include_router(graph_router)
api_v1_router.include_router(impact_router)
api_v1_router.include_router(chat_router)
api_v1_router.include_router(jobs_router)
