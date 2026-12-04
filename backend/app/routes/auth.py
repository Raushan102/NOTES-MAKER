"""Register, login, refresh, logout and current-user endpoints."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, status

from app.auth import SupabaseAuthError, get_current_user, supabase_auth_request
from app.schemas.auth import (
    AuthCredentials,
    AuthResponse,
    AuthUser,
    MeResponse,
    MessageResponse,
    RefreshRequest,
)

router = APIRouter(prefix="/auth", tags=["authentication"])


def _auth_response(data: dict[str, Any]) -> AuthResponse:
    raw_user = data.get("user") or {}
    user = AuthUser(
        id=str(raw_user["id"]),
        email=raw_user.get("email"),
        email_confirmed_at=raw_user.get("email_confirmed_at"),
    ) if raw_user.get("id") else None
    return AuthResponse(
        access_token=data.get("access_token"),
        refresh_token=data.get("refresh_token"),
        expires_in=data.get("expires_in"),
        expires_at=data.get("expires_at"),
        requires_email_confirmation=bool(user and not data.get("access_token")),
        user=user,
    )


def _raise_auth_error(exc: SupabaseAuthError) -> None:
    message = exc.message.lower()
    if "already registered" in message or "already been registered" in message:
        code = status.HTTP_409_CONFLICT
        detail = "An account with this email already exists."
    elif "invalid login credentials" in message or "invalid grant" in message:
        code = status.HTTP_401_UNAUTHORIZED
        detail = "Email or password is incorrect."
    elif "email not confirmed" in message:
        code = status.HTTP_403_FORBIDDEN
        detail = "Please confirm your email before logging in."
    elif exc.status_code in (400, 422):
        code = status.HTTP_400_BAD_REQUEST
        detail = exc.message
    else:
        code = status.HTTP_502_BAD_GATEWAY
        detail = "Supabase Auth could not complete the request."
    raise HTTPException(status_code=code, detail=detail) from exc


@router.post("/register", response_model=AuthResponse, status_code=201)
async def register(payload: AuthCredentials) -> AuthResponse:
    try:
        data = await supabase_auth_request(
            "POST",
            "/signup",
            payload={"email": payload.email, "password": payload.password},
        )
    except SupabaseAuthError as exc:
        _raise_auth_error(exc)
    return _auth_response(data)


@router.post("/login", response_model=AuthResponse)
async def login(payload: AuthCredentials) -> AuthResponse:
    try:
        data = await supabase_auth_request(
            "POST",
            "/token?grant_type=password",
            payload={"email": payload.email, "password": payload.password},
        )
    except SupabaseAuthError as exc:
        _raise_auth_error(exc)
    return _auth_response(data)


@router.post("/refresh", response_model=AuthResponse)
async def refresh(payload: RefreshRequest) -> AuthResponse:
    try:
        data = await supabase_auth_request(
            "POST",
            "/token?grant_type=refresh_token",
            payload={"refresh_token": payload.refresh_token},
        )
    except SupabaseAuthError as exc:
        _raise_auth_error(exc)
    return _auth_response(data)


@router.post("/logout", response_model=MessageResponse)
async def logout(user: dict[str, Any] = Depends(get_current_user), authorization: str | None = None) -> MessageResponse:
    # The access token is passed through the dedicated dependency in the route
    # below; the verified user is required so an unauthenticated caller cannot
    # revoke an arbitrary session.
    del user
    if not authorization:
        raise HTTPException(status_code=401, detail="Bearer access token is required.")
    token = authorization.split(" ", 1)[-1]
    try:
        await supabase_auth_request("POST", "/logout", access_token=token)
    except SupabaseAuthError as exc:
        _raise_auth_error(exc)
    return MessageResponse(message="Logged out successfully.")


@router.get("/me", response_model=MeResponse)
async def me(user: dict[str, Any] = Depends(get_current_user)) -> MeResponse:
    return MeResponse(user=AuthUser(
        id=user["id"],
        email=user.get("email"),
        email_confirmed_at=user.get("email_confirmed_at"),
    ))
