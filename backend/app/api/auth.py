"""Auth endpoints. Login is unauthenticated by design; tokens are stateless."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_role
from app.core.security import create_token, hash_password
from app.database.session import get_db
from sqlalchemy import func, select
from app.database import repository
from app.database.models import User, gen_id

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


class LoginRequest(BaseModel):
    username: str
    password: str


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str


class CreateUserRequest(BaseModel):
    username: str
    password: str
    role: str = "operator"


class RoleRequest(BaseModel):
    role: str


class DisabledRequest(BaseModel):
    disabled: bool


class ResetPasswordRequest(BaseModel):
    new_password: str


@router.post("/login")
def login(body: LoginRequest, request: Request, db: Session = Depends(get_db)):
    us = request.app.state.user_service
    user = us.authenticate(db, body.username, body.password)
    if user is None:
        raise HTTPException(401, "用户名或密码错误")
    token = create_token(us.secret(db), user.username, user.role, us.cfg.security.token_ttl_hours)
    return {"token": token, "username": user.username, "role": user.role,
            "expires_in_hours": us.cfg.security.token_ttl_hours}


@router.get("/me")
def me(request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user is None:  # auth disabled（本机开发模式）
        return {"username": "(anonymous)", "role": "admin", "auth_enabled": False}
    return {"username": user.username, "role": user.role, "auth_enabled": True}


@router.post("/change-password")
def change_password(body: ChangePasswordRequest, request: Request,
                    db: Session = Depends(get_db), user=Depends(get_current_user)):
    if user is None:
        raise HTTPException(400, "auth disabled")
    try:
        request.app.state.user_service.change_password(db, user.username,
                                                       body.old_password, body.new_password)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@router.get("/users", dependencies=[Depends(require_role("admin"))])
def list_users(request: Request, db: Session = Depends(get_db)):
    return request.app.state.user_service.list_users(db)


@router.post("/users", dependencies=[Depends(require_role("admin"))])
def create_user(body: CreateUserRequest, request: Request, db: Session = Depends(get_db)):
    try:
        request.app.state.user_service.create_user(db, body.username, body.password, body.role)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@router.post("/users/{username}/role", dependencies=[Depends(require_role("admin"))])
def set_role(username: str, body: RoleRequest, request: Request, db: Session = Depends(get_db)):
    try:
        request.app.state.user_service.set_role(db, username, body.role)
    except (ValueError, LookupError) as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@router.post("/users/{username}/disabled", dependencies=[Depends(require_role("admin"))])
def set_disabled(username: str, body: DisabledRequest, request: Request, db: Session = Depends(get_db)):
    try:
        request.app.state.user_service.set_disabled(db, username, body.disabled)
    except (ValueError, LookupError) as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@router.post("/users/{username}/reset-password", dependencies=[Depends(require_role("admin"))])
def reset_password(username: str, body: ResetPasswordRequest, request: Request,
                   db: Session = Depends(get_db)):
    try:
        request.app.state.user_service.reset_password(db, username, body.new_password)
    except (ValueError, LookupError) as e:
        raise HTTPException(400, str(e))
    return {"ok": True}

class BootstrapRequest(BaseModel):
    username: str
    password: str


@router.get("/status")
def auth_status(request: Request, db: Session = Depends(get_db)):
    """未认证可访问：前端据此判断显示登录表单还是首次初始化表单。"""
    us = request.app.state.user_service
    n = db.scalar(select(func.count()).select_from(User)) or 0
    return {"auth_enabled": us.cfg.security.auth_enabled,
            "users": int(n),
            "needs_bootstrap": bool(us.cfg.security.auth_enabled and n == 0)}


@router.post("/bootstrap")
def web_bootstrap(body: BootstrapRequest, request: Request, db: Session = Depends(get_db)):
    """首次初始化：仅当系统中没有任何用户时可用；成功后直接返回令牌（免再登录一次）。"""
    us = request.app.state.user_service
    if not us.cfg.security.auth_enabled:
        raise HTTPException(400, "auth_enabled=false，无需初始化")
    n = db.scalar(select(func.count()).select_from(User)) or 0
    if n > 0:
        raise HTTPException(409, "系统已初始化（已存在用户），请直接登录")
    username = body.username.strip()
    if not username:
        raise HTTPException(400, "username 不能为空")
    if len(body.password) < 8:
        raise HTTPException(400, "密码至少 8 位")
    user = User(id=gen_id(), username=username,
                password_hash=hash_password(body.password), role="admin")
    db.add(user)
    repository.audit(db, "user.bootstrap_web", entity_type="user", entity_id=user.id,
                     detail={"username": username})
    db.commit()
    token = create_token(us.secret(db), user.username, user.role, us.cfg.security.token_ttl_hours)
    return {"token": token, "username": user.username, "role": user.role,
            "expires_in_hours": us.cfg.security.token_ttl_hours}
