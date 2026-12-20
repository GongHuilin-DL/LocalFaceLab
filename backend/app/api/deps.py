"""Shared FastAPI auth dependencies (Phase 6)."""
from __future__ import annotations

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import decode_token
from app.database.models import User
from app.database.session import get_db

ROLE_RANK = {"viewer": 0, "operator": 1, "admin": 2}


def _token_from(request: Request) -> str | None:
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return auth[7:].strip() or None
    # <img>/WebSocket 无法携带 header，允许 ?token=（仅本机部署，见已知限制）
    return request.query_params.get("token")


def get_current_user(request: Request, db: Session = Depends(get_db)):
    """Return User, or None when auth is disabled (local dev bypass)."""
    us = request.app.state.user_service
    if not us.cfg.security.auth_enabled:
        return None
    token = _token_from(request)
    if not token:
        raise HTTPException(401, "未登录")
    payload = decode_token(us.secret(db), token)
    if payload is None:
        raise HTTPException(401, "令牌无效或已过期")
    user = db.scalar(select(User).where(User.username == payload.sub))
    if user is None or user.disabled:
        raise HTTPException(401, "用户不存在或已停用")
    return user


def auth_guard(request: Request, db: Session = Depends(get_db)):
    """Router-level guard: role inferred from HTTP method + path."""
    us = request.app.state.user_service
    if not us.cfg.security.auth_enabled:
        return None
    if request.url.path == "/api/v1/health":
        return None
    user = get_current_user(request, db)
    if request.url.path.startswith("/api/v1/admin"):
        need = "admin"
    elif request.method in ("GET", "HEAD"):
        need = "viewer"
    else:
        need = "operator"
    if ROLE_RANK.get(user.role, 0) < ROLE_RANK[need]:
        raise HTTPException(403, f"权限不足，需要 {need} 及以上角色")
    return user


def require_role(minimum: str):
    def _dep(request: Request, db: Session = Depends(get_db)):
        user = get_current_user(request, db)
        if user is not None and ROLE_RANK.get(user.role, 0) < ROLE_RANK[minimum]:
            raise HTTPException(403, f"权限不足，需要 {minimum} 角色")
        return user
    return _dep
