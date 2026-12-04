"""Request and response schemas for Supabase-backed authentication."""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class AuthCredentials(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=20, max_length=4096)


class AuthUser(BaseModel):
    id: str
    email: str | None = None
    email_confirmed_at: str | None = None


class AuthResponse(BaseModel):
    access_token: str | None = None
    refresh_token: str | None = None
    token_type: str = "bearer"
    expires_in: int | None = None
    expires_at: int | None = None
    requires_email_confirmation: bool = False
    user: AuthUser | None = None


class MessageResponse(BaseModel):
    message: str


class MeResponse(BaseModel):
    user: AuthUser
