"""FastAPI app: CORS, routers, error handling.

    uvicorn app.main:app --reload
"""
from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app import __version__
from app.config import get_settings
from app.db import init_db
from app.services.note_generation_jobs import (
    recover_interrupted_note_generation_jobs,
    resume_queued_note_generation_jobs,
)
from app.errors import AppError
from app.routes import auth, chat, health, jobs, notes, syllabus, tests, topics, user_notes, note_hierarchy, note_generation, note_quiz, note_learning, note_chat, note_practice_tests, note_remedial_quiz

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("app")
MAX_BODY_BYTES = 256 * 1024


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    init_db()
    recovered = recover_interrupted_note_generation_jobs()
    if recovered:
        logger.warning("marked %s stale private note generation jobs as failed", recovered)
    resumed = resume_queued_note_generation_jobs()
    if resumed:
        logger.info("resumed %s queued private note generation jobs", resumed)
    _load_seed_if_empty()
    yield


def _load_seed_if_empty() -> None:
    if not get_settings().auto_load_seed:
        return
    from app.db import SessionLocal
    from app.models import Topic
    from app.seed.load_seed import load_seed

    with SessionLocal() as db:
        empty = db.query(Topic.id).first() is None
    if empty:
        result = load_seed()
        logger.info("empty database: loaded the seed content for %s topics", result["topics"])


app = FastAPI(
    title="Notes Maker API",
    version=__version__,
    lifespan=lifespan,
    # The API does not configure OpenTelemetry providers/exporters. Disable
    # FastAPI's optional native telemetry middleware so installing the
    # framework's OpenTelemetry extra indirectly cannot break every request.
    telemetry={"tracing": False, "metrics": False, "logs": False},
)


async def limit_body_size(request: Request, call_next: Any) -> Any:
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > MAX_BODY_BYTES:
        return JSONResponse(status_code=400, content={"detail": "The request body is too large.", "code": "invalid_input"})
    return await call_next(request)


app.middleware("http")(limit_body_size)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origin_list,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(AppError)
async def app_error_handler(_request: Request, exc: AppError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message, "code": exc.code})


@app.exception_handler(RequestValidationError)
async def validation_error_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
    problems = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error.get("loc", ()) if part != "body")
        problems.append(f"{location or 'body'}: {error.get('msg', 'invalid')}")
    detail = "; ".join(problems)[:400] or "Invalid request body."
    return JSONResponse(status_code=400, content={"detail": detail, "code": "invalid_input"})


@app.exception_handler(Exception)
async def unexpected_error_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Internal server error.", "code": "internal_error"})


app.include_router(health.router, prefix="/api")
app.include_router(auth.router, prefix="/api")
app.include_router(user_notes.router, prefix="/api")
app.include_router(note_hierarchy.router, prefix="/api")
app.include_router(note_generation.router, prefix="/api")
app.include_router(note_quiz.router, prefix="/api")
app.include_router(note_learning.router, prefix="/api")
app.include_router(note_chat.router, prefix="/api")
app.include_router(note_practice_tests.router, prefix="/api")
app.include_router(note_remedial_quiz.router, prefix="/api")

# The former global demo APIs use a shared STUDENT_ID and are not multi-user
# safe. Keep them opt-in for backward compatibility; private note APIs above
# are the default application surface.
if get_settings().enable_legacy_demo_api:
    logger.warning("legacy global demo APIs are enabled; use only for local compatibility testing")
    app.include_router(syllabus.router, prefix="/api")
    app.include_router(topics.router, prefix="/api")
    app.include_router(notes.router, prefix="/api")
    app.include_router(tests.router, prefix="/api")
    app.include_router(chat.router, prefix="/api")
    app.include_router(jobs.router, prefix="/api")
