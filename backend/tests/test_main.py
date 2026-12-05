"""HTTP middleware tests for bounded request bodies."""
from __future__ import annotations

import asyncio

from app.main import BodySizeLimitMiddleware


def test_request_body_limit_catches_chunked_bodies_without_content_length():
    messages = [
        {"type": "http.request", "body": b"a" * 70, "more_body": True},
        {"type": "http.request", "body": b"b" * 31, "more_body": False},
    ]
    sent = []

    async def receive():
        return messages.pop(0)

    async def send(message):
        sent.append(message)

    async def application(scope, receive, send):
        while True:
            message = await receive()
            if not message.get("more_body"):
                break
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    middleware = BodySizeLimitMiddleware(application, max_body_bytes=100)
    asyncio.run(middleware({"type": "http", "headers": []}, receive, send))

    assert sent[0]["status"] == 413
    assert b"too large" in sent[1]["body"]


def test_request_body_limit_rejects_large_content_length_before_reading():
    sent = []
    receive_called = False

    async def receive():
        nonlocal receive_called
        receive_called = True
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    async def application(scope, receive, send):
        raise AssertionError("The application must not receive an oversized request.")

    middleware = BodySizeLimitMiddleware(application, max_body_bytes=100)
    asyncio.run(middleware(
        {"type": "http", "headers": [(b"content-length", b"101")]},
        receive,
        send,
    ))

    assert sent[0]["status"] == 413
    assert receive_called is False
