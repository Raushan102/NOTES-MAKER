"""Supabase Auth route tests; all network calls are mocked."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.auth import SupabaseAuthError
from app.main import app


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


def test_register_returns_supabase_session(client, monkeypatch):
    async def fake_request(method, path, *, payload=None, access_token=None):
        assert method == "POST"
        assert path == "/signup"
        assert payload["email"] == "student@example.com"
        return {
            "access_token": "access-token",
            "refresh_token": "refresh-token",
            "expires_in": 3600,
            "user": {"id": "user-123", "email": "student@example.com"},
        }

    monkeypatch.setattr("app.routes.auth.supabase_auth_request", fake_request)
    response = client.post("/api/auth/register", json={
        "email": "student@example.com", "password": "strong-password"
    })
    assert response.status_code == 201
    body = response.json()
    assert body["access_token"] == "access-token"
    assert body["refresh_token"] == "refresh-token"
    assert body["user"]["id"] == "user-123"
    assert body["requires_email_confirmation"] is False


def test_register_email_confirmation_required(client, monkeypatch):
    async def fake_request(*args, **kwargs):
        return {"id": "user-456", "email": "confirm@example.com", "role": "authenticated"}

    monkeypatch.setattr("app.routes.auth.supabase_auth_request", fake_request)
    response = client.post("/api/auth/register", json={
        "email": "confirm@example.com", "password": "strong-password"
    })
    assert response.status_code == 201
    assert response.json()["requires_email_confirmation"] is True
    assert response.json()["access_token"] is None


def test_register_duplicate_email_returns_conflict(client, monkeypatch):
    async def fake_request(*args, **kwargs):
        raise SupabaseAuthError(422, "User already registered")

    monkeypatch.setattr("app.routes.auth.supabase_auth_request", fake_request)
    response = client.post("/api/auth/register", json={
        "email": "student@example.com", "password": "strong-password"
    })
    assert response.status_code == 409


def test_login_returns_access_and_refresh_tokens(client, monkeypatch):
    async def fake_request(method, path, *, payload=None, access_token=None):
        assert path == "/token?grant_type=password"
        return {
            "access_token": "new-access",
            "refresh_token": "new-refresh",
            "user": {"id": "user-123", "email": payload["email"]},
        }

    monkeypatch.setattr("app.routes.auth.supabase_auth_request", fake_request)
    response = client.post("/api/auth/login", json={
        "email": "student@example.com", "password": "strong-password"
    })
    assert response.status_code == 200
    assert response.json()["access_token"] == "new-access"


def test_invalid_login_returns_401(client, monkeypatch):
    async def fake_request(*args, **kwargs):
        raise SupabaseAuthError(400, "Invalid login credentials")

    monkeypatch.setattr("app.routes.auth.supabase_auth_request", fake_request)
    response = client.post("/api/auth/login", json={
        "email": "student@example.com", "password": "wrong-password"
    })
    assert response.status_code == 401


def test_refresh_rotates_tokens(client, monkeypatch):
    async def fake_request(method, path, *, payload=None, access_token=None):
        assert path == "/token?grant_type=refresh_token"
        assert payload["refresh_token"] == "old-refresh-token-with-extra-length"
        return {
            "access_token": "rotated-access",
            "refresh_token": "rotated-refresh",
            "user": {"id": "user-123", "email": "student@example.com"},
        }

    monkeypatch.setattr("app.routes.auth.supabase_auth_request", fake_request)
    response = client.post("/api/auth/refresh", json={"refresh_token": "old-refresh-token-with-extra-length"})
    assert response.status_code == 200
    assert response.json()["refresh_token"] == "rotated-refresh"


def test_me_requires_and_validates_bearer_token(client, monkeypatch):
    async def fake_request(method, path, *, payload=None, access_token=None):
        assert method == "GET" and path == "/user"
        assert access_token == "valid-access"
        return {"id": "user-123", "email": "student@example.com"}

    monkeypatch.setattr("app.auth.supabase_auth_request", fake_request)
    missing = client.get("/api/auth/me")
    assert missing.status_code == 401
    response = client.get("/api/auth/me", headers={"Authorization": "Bearer valid-access"})
    assert response.status_code == 200
    assert response.json()["user"]["id"] == "user-123"


def test_me_rejects_expired_or_invalid_token(client, monkeypatch):
    async def fake_request(*args, **kwargs):
        raise SupabaseAuthError(401, "invalid token")

    monkeypatch.setattr("app.auth.supabase_auth_request", fake_request)
    response = client.get("/api/auth/me", headers={"Authorization": "Bearer expired-token"})
    assert response.status_code == 401


def test_logout_revokes_authenticated_session(client, monkeypatch):
    calls = []

    async def fake_request(method, path, *, payload=None, access_token=None):
        calls.append((method, path, access_token))
        if path == "/user":
            return {"id": "user-123", "email": "student@example.com"}
        return {}

    monkeypatch.setattr("app.routes.auth.supabase_auth_request", fake_request)
    monkeypatch.setattr("app.auth.supabase_auth_request", fake_request)
    response = client.post("/api/auth/logout", headers={"Authorization": "Bearer access-token"})
    assert response.status_code == 200
    assert calls[-1] == ("POST", "/logout", "access-token")
