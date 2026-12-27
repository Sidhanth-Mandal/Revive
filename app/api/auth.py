"""Minimal desk login: shared password (Secret Manager) -> signed, HttpOnly session cookie."""
from __future__ import annotations

import hmac
import time
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from pydantic import BaseModel, Field

from app.config import get_settings

COOKIE = "rv_session"
MAX_AGE_S = 12 * 3600
router = APIRouter()
_attempts: dict[str, list[float]] = defaultdict(list)


def _ser() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(get_settings().app_secret, salt="ops-session")


class LoginIn(BaseModel):
    password: str = Field(max_length=200)
    name: str = Field(default="desk", max_length=40)


def current_agent(request: Request) -> str:
    tok = request.cookies.get(COOKIE)
    if not tok:
        raise HTTPException(401, "login required")
    try:
        data = _ser().loads(tok, max_age=MAX_AGE_S)
    except (BadSignature, SignatureExpired):
        raise HTTPException(401, "session expired") from None
    return str(data.get("name") or "desk")


Agent = Depends(current_agent)


@router.post("/api/ops/login")
def login(body: LoginIn, request: Request, response: Response):
    ip = request.client.host if request.client else "?"
    now = time.time()
    _attempts[ip] = [t for t in _attempts[ip] if now - t < 300]
    if len(_attempts[ip]) >= 10:
        raise HTTPException(429, "too many attempts, try again in a few minutes")
    _attempts[ip].append(now)
    if not hmac.compare_digest(body.password.encode(), get_settings().ops_password.encode()):
        raise HTTPException(401, "wrong password")
    name = "".join(ch for ch in body.name if ch.isalnum() or ch in " -_.")[:40] or "desk"
    response.set_cookie(COOKIE, _ser().dumps({"name": name}), max_age=MAX_AGE_S, httponly=True, samesite="lax",
                        secure=request.url.scheme == "https")
    return {"ok": True, "name": name}


@router.post("/api/ops/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE)
    return {"ok": True}


@router.get("/api/ops/me")
def me(agent: str = Agent):
    return {"name": agent}
