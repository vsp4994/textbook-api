"""Composition root: connect routers and infrastructure without business logic."""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.auth.dependencies import Database
from app.auth.router import router as auth_router
from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.middleware import BodyLimitMiddleware
from app.drive.router import router as drive_router
from app.notifications.router import router as notifications_router

settings = get_settings()
app = FastAPI(
    title="Textbook API",
    version="0.1.0",
    docs_url="/docs" if settings.environment == "development" else None,
    redoc_url=None,
)
app.add_middleware(BodyLimitMiddleware, limit=settings.max_body_bytes)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Content-Type", "X-Textbook-Request", "X-Textbook-User"],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    return response


@app.exception_handler(ApiError)
async def api_error_handler(request: Request, error: ApiError):
    headers = {"Retry-After": "30"} if error.status == 503 else None
    return JSONResponse(
        {"code": error.code, "message": error.message}, status_code=error.status, headers=headers
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, error: RequestValidationError):
    # Pydantic's raw error may include submitted notebook content or push keys.
    return JSONResponse(
        {"code": "invalid_request", "message": "Request validation failed."}, status_code=422
    )


@app.exception_handler(IntegrityError)
async def conflict_handler(request: Request, error: IntegrityError):
    return JSONResponse(
        {"code": "concurrent_update", "message": "Please retry this operation."}, status_code=409
    )


@app.get("/health")
def health(db: Database):
    db.execute(text("SELECT 1"))
    return {"status": "ok"}


for router in (auth_router, drive_router, notifications_router):
    app.include_router(router, prefix="/api/v1")
