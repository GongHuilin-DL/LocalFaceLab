"""User accounts: first-run bootstrap, login, password/role management (Phase 6)."""
from __future__ import annotations

import logging
import secrets

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import AppConfig
from app.core.security import hash_password, verify_password
from app.database import repository
from app.database.models import User, gen_id

logger = logging.getLogger("facelab.auth")

ROLES = ("viewer", "operator", "admin")
MIN_PASSWORD_LEN = 8


class UserService:
    def __init__(self, cfg: AppConfig):
        self.cfg = cfg

    # -- server secret -------------------------------------------------------
    def secret(self, session: Session) -> bytes:
        hexed = repository.get_setting(session, "security.secret")
        if not hexed:
            hexed = secrets.token_hex(32)
            repository.set_setting(session, "security.secret", hexed)
            session.commit()
        return bytes.fromhex(hexed)

    # -- first-run bootstrap ---------------------------------------------------
    def bootstrap(self, session: Session) -> dict | None:
        n = session.scalar(select(func.count()).select_from(User)) or 0
        if n:
            return None
        one_time = secrets.token_urlsafe(12)
        user = User(id=gen_id(), username=self.cfg.security.bootstrap_username,
                    password_hash=hash_password(one_time), role="admin")
        session.add(user)
        repository.audit(session, "user.bootstrap", "user", user.id, {"username": user.username})
        session.commit()
        info = {"username": user.username, "password": one_time}
        f = self.cfg.data_dir / "bootstrap_admin.txt"
        try:
            f.write_text(
                f"username: {user.username}\npassword: {one_time}\n"
                "请立即登录并修改密码，随后删除本文件。\n",
                encoding="utf-8",
            )
            info["one_time_file"] = str(f)
        except OSError as e:
            # 文件写不进去时退化为控制台输出，保证一定能拿到初始密码
            logger.warning("could not write %s (%s); one-time password for %s: %s",
                           f, e, user.username, one_time)
            info["one_time_file"] = "(see backend console log)"
        return info

    # -- login -----------------------------------------------------------------
    def authenticate(self, session: Session, username: str, password: str) -> User | None:
        user = session.scalar(select(User).where(User.username == username))
        if user is None or user.disabled:
            return None
        if not verify_password(password, user.password_hash):
            return None
        return user

    # -- management --------------------------------------------------------------
    def _get(self, session: Session, username: str) -> User:
        user = session.scalar(select(User).where(User.username == username))
        if user is None:
            raise LookupError(f"user not found: {username}")
        return user

    def create_user(self, session: Session, username: str, password: str, role: str = "operator") -> User:
        if role not in ROLES:
            raise ValueError(f"role must be one of {ROLES}")
        if len(password) < MIN_PASSWORD_LEN:
            raise ValueError(f"password must be >= {MIN_PASSWORD_LEN} chars")
        if session.scalar(select(User).where(User.username == username)):
            raise ValueError(f"username exists: {username}")
        u = User(id=gen_id(), username=username, password_hash=hash_password(password), role=role)
        session.add(u)
        repository.audit(session, "user.create", "user", u.id, {"role": role})
        session.commit()
        return u

    def change_password(self, session: Session, username: str, old_password: str, new_password: str) -> None:
        u = self._get(session, username)
        if not verify_password(old_password, u.password_hash):
            raise ValueError("old password incorrect")
        if len(new_password) < MIN_PASSWORD_LEN:
            raise ValueError(f"password must be >= {MIN_PASSWORD_LEN} chars")
        u.password_hash = hash_password(new_password)
        repository.audit(session, "user.change_password", "user", u.id)
        session.commit()

    def reset_password(self, session: Session, username: str, new_password: str, actor: str = "admin") -> None:
        u = self._get(session, username)
        if len(new_password) < MIN_PASSWORD_LEN:
            raise ValueError(f"password must be >= {MIN_PASSWORD_LEN} chars")
        u.password_hash = hash_password(new_password)
        repository.audit(session, "user.reset_password", "user", u.id, {"actor": actor})
        session.commit()

    def set_role(self, session: Session, username: str, role: str) -> None:
        if role not in ROLES:
            raise ValueError(f"role must be one of {ROLES}")
        u = self._get(session, username)
        u.role = role
        repository.audit(session, "user.set_role", "user", u.id, {"role": role})
        session.commit()

    def set_disabled(self, session: Session, username: str, disabled: bool) -> None:
        u = self._get(session, username)
        if disabled and u.role == "admin":
            admins = session.scalar(
                select(func.count()).select_from(User)
                .where(User.role == "admin", User.disabled.is_(False))) or 0
            if admins <= 1:
                raise ValueError("cannot disable the last admin")
        u.disabled = bool(disabled)
        repository.audit(session, "user.set_disabled", "user", u.id, {"disabled": bool(disabled)})
        session.commit()

    def list_users(self, session: Session) -> list[dict]:
        rows = session.scalars(select(User).order_by(User.created_at)).all()
        return [{"username": u.username, "role": u.role, "disabled": u.disabled,
                 "created_at": u.created_at.isoformat() if u.created_at else None} for u in rows]
