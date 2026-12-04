"""Supabase Auth integration and bearer-token verification.

The backend uses the project's publishable/anon key only. The Supabase
service-role key is intentionally not required by this authentication flow.
"""
from __future__ import annotations

from typing import Any

import httpx
from fastapi import Header, HTTPException, status

from app.config import get_settings


class SupabaseAuthError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        self.status_code = status_code
        self.message = message
        super().__init__(message)


def _configuration() -> tuple[str, str]:
    settings = get_settings()
    if not settings.supabase_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Supabase Auth is not configured. Set SUPABASE_URL and SUPABASE_ANON_KEY.",
        )
    return (
        settings.supabase_url.rstrip("/"),
        settings.supabase_anon_key.get_secret_value(),
    )


async def supabase_auth_request(
    method: str,
    path: str,
    *,
    payload: dict[str, Any] | None = None,
    access_token: str | None = None,
) -> dict[str, Any]:
    """Call Supabase Auth REST API without exposing credentials in errors."""
    base_url, anon_key = _configuration()
    # Publishable/anon keys belong in apikey, not Authorization. The latter
    # carries only a real user access token when one is available.
    headers = {"apikey": anon_key, "Content-Type": "application/json"}
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0)) as client:
            response = await client.request(
                method,
                f"{base_url}/auth/v1{path}",
                headers=headers,
                json=payload,
            )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not reach Supabase Auth. Check the project URL and try again.",
        ) from exc

    if response.status_code >= 400:
        try:
            body = response.json()
        except ValueError:
            body = {}
        message = (
            body.get("msg")
            or body.get("message")
            or body.get("error_description")
            or body.get("error")
            or "Supabase Auth rejected the request."
        )
        raise SupabaseAuthError(response.status_code, str(message)[:240])

    if response.status_code == 204 or not response.content:
        return {}
    try:
        data = response.json()
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase Auth returned an invalid response.",
        ) from exc
    return data if isinstance(data, dict) else {}


async def get_current_user(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    """Validate a Supabase access token against Supabase Auth's user endpoint."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="A valid Bearer access token is required.")
    token = authorization.split(" ", 1)[1].strip()
    if not token:
        raise HTTPException(status_code=401, detail="A valid Bearer access token is required.")
    try:
        user = await supabase_auth_request("GET", "/user", access_token=token)
    except SupabaseAuthError as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired access token.") from exc
    user_id = user.get("id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Supabase did not return a valid user.")
    return {
        "id": str(user_id),
        "email": user.get("email"),
        "role": user.get("role", "authenticated"),
        "email_confirmed_at": user.get("email_confirmed_at"),
        "user_metadata": user.get("user_metadata") or {},
    }
