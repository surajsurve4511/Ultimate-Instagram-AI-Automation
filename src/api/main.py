"""
FastAPI Application — The dashboard backend for the Instagram AI Automation System.

Provides RESTful API endpoints for:
- User authentication (register, login)
- Instagram account management
- User profile & brain management
- Content generation and management
- Content calendar & scheduling
- Publishing
- Analytics & quality checks
- System diagnostics & error tracking

Run with: uvicorn src.api.main:app --reload
Docs: http://localhost:8000/docs (OpenAPI/Swagger)
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles

from src.config.settings import SETTINGS
from src.core.logging_config import setup_logging, get_logger
from src.api.routes.auth import get_current_user
from src.database.connection import engine

# Initialize logging FIRST, before anything else
setup_logging(
    console_level=SETTINGS.LOG_LEVEL,
    file_level="DEBUG",
    error_file_level="ERROR",
)

logger = get_logger("api.main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup and shutdown events."""
    logger.info("=" * 60)
    logger.info("Instagram AI Automation System v2.0.0 starting...")
    logger.info("=" * 60)

    SETTINGS.create_directories()
    logger.info("Directories created")

    if len(SETTINGS.JWT_SECRET) < 32 or SETTINGS.JWT_SECRET.startswith(("change-this", "replace-with")):
        raise RuntimeError("Set JWT_SECRET to at least 32 random characters before starting the API")
    if not SETTINGS.ENCRYPTION_KEY:
        raise RuntimeError("Set ENCRYPTION_KEY before starting the API")
    from src.auth.auth_service import get_fernet
    get_fernet()
    logger.info("Database schema is managed by Alembic; run alembic upgrade head before startup")

    # Verify Gemini AI
    try:
        from src.ai.gemini_brain import GeminiBrain
        brain = GeminiBrain()
        status = brain.health_check()
        if status.get("all_ok"):
            logger.info("Gemini AI: ALL MODELS OK")
        else:
            logger.warning("Gemini AI: DEGRADED - %s", status)
    except Exception as e:
        logger.error("Gemini AI: FAILED TO INITIALIZE - %s", e)

    # Start background scheduler
    from src.scheduler.job_runner import start_scheduler, stop_scheduler
    start_scheduler()
    logger.info("Background scheduler started")

    logger.info("System ready. Swagger docs at http://%s:%s/docs", SETTINGS.APP_HOST, SETTINGS.APP_PORT)
    yield

    # Shutdown
    stop_scheduler()
    logger.info("Shutting down...")


app = FastAPI(
    title="Instagram AI Automation",
    description=(
        "Multi-user Instagram content automation powered by Gemini AI. "
        "Generate, schedule, and publish Instagram content using AI."
    ),
    version="2.0.0",
    lifespan=lifespan,
)


# ========== Global Error Handler ==========

@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """Catch all unhandled exceptions, log them, and return a clean error response."""
    from src.core.logging_config import log_error
    log_error("api", f"{request.method} {request.url.path}", exc, context={
        "method": request.method,
        "url": request.url.path,
        "client": request.client.host if request.client else "unknown",
    })
    return JSONResponse(
        status_code=500,
        content={
            "error": "Internal server error",
            "path": request.url.path,
        },
    )


# ========== Middleware ==========

# CORS — allow frontend to connect
app.add_middleware(
    CORSMiddleware,
    allow_origins=SETTINGS.APP_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Serve media files (for Instagram to fetch published images)
app.mount("/media", StaticFiles(directory=SETTINGS.IMAGES_STORAGE_PATH), name="media")

# Serve frontend static files (CSS, JS)
import os
_frontend_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "frontend")
if os.path.isdir(_frontend_dir):
    app.mount("/frontend", StaticFiles(directory=_frontend_dir), name="frontend")


# ========== Register All Routes ==========

from src.api.routes import auth, content, analytics, profile, calendar, accounts, campaigns

app.include_router(auth.router, prefix="/api/auth", tags=["Authentication"])
app.include_router(accounts.router, prefix="/api/accounts", tags=["Accounts"])
app.include_router(profile.router, prefix="/api/profile", tags=["Profile & Brain"], dependencies=[Depends(get_current_user)])
app.include_router(content.router, prefix="/api/content", tags=["Content"], dependencies=[Depends(get_current_user)])
app.include_router(calendar.router, prefix="/api/calendar", tags=["Calendar"], dependencies=[Depends(get_current_user)])
app.include_router(campaigns.router, prefix="/api/campaigns", tags=["Campaigns"], dependencies=[Depends(get_current_user)])
app.include_router(analytics.router, prefix="/api/analytics", tags=["Analytics"], dependencies=[Depends(get_current_user)])


# ========== System Endpoints ==========

@app.get("/", tags=["System"])
async def root():
    """Serve the dashboard frontend."""
    import os
    index_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "frontend", "index.html")
    if os.path.exists(index_path):
        return FileResponse(index_path, media_type="text/html")
    return {"status": "ok", "app": "Instagram AI Automation", "version": "2.0.0"}


@app.get("/health", tags=["System"])
async def health_check():
    """Return a small, non-sensitive liveness/readiness response."""
    from sqlalchemy import text
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
        database = "connected"
    except Exception:
        database = "unavailable"
    from src.scheduler.job_runner import get_scheduler_status
    return {
        "status": "healthy" if database == "connected" else "degraded",
        "database": database,
        "scheduler": get_scheduler_status(),
        "ai_configured": bool(SETTINGS.GEMINI_API_KEY),
    }


@app.get("/debug/errors", tags=["System"])
async def _debug_errors_disabled():
    return JSONResponse(status_code=404, content={"detail": "Not found"})

@app.post("/debug/errors/clear", tags=["System"])
async def _debug_clear_disabled():
    return JSONResponse(status_code=404, content={"detail": "Not found"})
