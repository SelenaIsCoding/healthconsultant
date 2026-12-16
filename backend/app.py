"""FastAPI application entry point and cross-origin middleware configuration."""

import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.api.routes import router
from backend.api.knowledge_routes import router as knowledge_router
from backend.core.logging import configure_logging

configure_logging()

app = FastAPI(title="AI 健康咨询师 API")

cors_origins = [
    origin.strip()
    for origin in os.getenv("CORS_ALLOWED_ORIGINS", "http://localhost:5173").split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
from backend.api.health_routes import router as health_router

app.include_router(health_router)
from backend.api.skill_routes import router as skill_router

app.include_router(skill_router)
from backend.api.plan_routes import router as plan_router

app.include_router(plan_router)
app.include_router(router)
app.include_router(knowledge_router)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "backend.app:app",
        host="0.0.0.0",
        port=int(os.getenv("VUE_API_PORT", "8787")),
        reload=True,
    )
