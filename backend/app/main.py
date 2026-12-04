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
from app.errors import AppError
from app.routes import chat, health, jobs, notes, syllabus, tests, topics

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("app")

# Hard ceiling on a request body. The per-field limits (syllabus 20,000
# characters, chat 1,000 characters) are enforced by the schemas.
MAX_BODY_BYTES = 256 * 1024


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    init_db()
    _load_seed_if_empty()
    yield


def _load_seed_if_empty() -> None:
    """A fresh database starts with the four demo topics and their seed content.

    Running `python -m app.seed.load_seed` by hand does the same thing; this
    only fills an empty database, so a syllabus the student pasted is never
    overwritten.
    """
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


app = FastAPI(title="Notes Maker API", version=__version__, lifespan=lifespan)


async def limit_body_size(request: Request, call_next: Any) -> Any:
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > MAX_BODY_BYTES:
        return JSONResponse(
            status_code=400,
            content={"detail": "The request body is too large.", "code": "invalid_input"},
        )
    return await call_next(request)


# The last middleware added is the outermost, so CORS wraps the body limit and
# every error response carries the CORS headers too.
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
    return JSONResponse(
        status_code=exc.status_code, content={"detail": exc.message, "code": exc.code}
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
    """Invalid input is a 400. Only the field and the reason are returned."""
    problems = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error.get("loc", ()) if part != "body")
        problems.append(f"{location or 'body'}: {error.get('msg', 'invalid')}")
    detail = "; ".join(problems)[:400] or "Invalid request body."
    return JSONResponse(status_code=400, content={"detail": detail, "code": "invalid_input"})


@app.exception_handler(Exception)
async def unexpected_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Never leak a stack trace to the client; log it on the server instead."""
    logger.exception("unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500, content={"detail": "Internal server error.", "code": "internal_error"}
    )


app.include_router(health.router, prefix="/api")
app.include_router(syllabus.router, prefix="/api")
app.include_router(topics.router, prefix="/api")
app.include_router(notes.router, prefix="/api")
app.include_router(tests.router, prefix="/api")
app.include_router(chat.router, prefix="/api")
app.include_router(jobs.router, prefix="/api")
