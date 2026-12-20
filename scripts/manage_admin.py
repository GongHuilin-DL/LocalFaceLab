"""LocalFaceLab 账号管理 CLI —— 管理员自举与密码找回。

用法（仓库根目录、已激活环境；建议后端停止时执行，WAL 下通常也可并行）:
  python scripts/manage_admin.py status
  python scripts/manage_admin.py bootstrap [--username admin]
  python scripts/manage_admin.py reset-password --username admin --password "NewPass#123"
  python scripts/manage_admin.py create --username ops --password "NewPass#123" --role operator
  python scripts/manage_admin.py set-role --username ops --role admin
  python scripts/manage_admin.py set-disabled --username ops --disabled true
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.config import AppConfig                             # noqa: E402
from app.database import session as dbsession                     # noqa: E402
from app.services.user_service import ROLES, UserService          # noqa: E402


def _db(cfg: AppConfig):
    cfg.ensure_dirs()
    dbsession.init_db(cfg)
    return dbsession.SessionLocal()


def cmd_status(cfg: AppConfig, args) -> None:
    db = _db(cfg)
    try:
        users = UserService(cfg).list_users(db)
        f = cfg.data_dir / "bootstrap_admin.txt"
        print(f"data dir       : {cfg.data_dir}")
        print(f"db file        : {cfg.db_path}  (exists={cfg.db_path.exists()})")
        print(f"bootstrap file : {f}  (exists={f.exists()})")
        print(f"auth_enabled   : {cfg.security.auth_enabled}")
        print(f"users ({len(users)}):")
        for u in users:
            print(f"  - {u['username']:<20} role={u['role']:<8} disabled={u['disabled']}")
        if not users:
            print("  （无用户）→ 运行: python scripts/manage_admin.py bootstrap")
    finally:
        db.close()


def cmd_bootstrap(cfg: AppConfig, args) -> None:
    if args.username:
        cfg.security.bootstrap_username = args.username
    db = _db(cfg)
    try:
        info = UserService(cfg).bootstrap(db)
        if info is None:
            print("已存在用户，跳过 bootstrap。忘记密码: reset-password")
            return
        print(f"created admin : {info['username']}")
        print(f"one-time pwd  : {info['password']}")
        print(f"creds file    : {info.get('one_time_file')}")
        print("→ 立即用该账号登录并修改密码，然后删除一次性密码文件。")
    finally:
        db.close()


def cmd_reset_password(cfg: AppConfig, args) -> None:
    db = _db(cfg)
    try:
        UserService(cfg).reset_password(db, args.username, args.password, actor="cli")
        print(f"password updated: {args.username}")
    finally:
        db.close()


def cmd_create(cfg: AppConfig, args) -> None:
    db = _db(cfg)
    try:
        UserService(cfg).create_user(db, args.username, args.password, args.role)
        print(f"user created: {args.username} (role={args.role})")
    finally:
        db.close()


def cmd_set_role(cfg: AppConfig, args) -> None:
    db = _db(cfg)
    try:
        UserService(cfg).set_role(db, args.username, args.role)
        print(f"role updated: {args.username} → {args.role}")
    finally:
        db.close()


def cmd_set_disabled(cfg: AppConfig, args) -> None:
    db = _db(cfg)
    try:
        UserService(cfg).set_disabled(db, args.username, args.disabled == "true")
        print(f"disabled={args.disabled == 'true'}: {args.username}")
    finally:
        db.close()


def main() -> None:
    cfg = AppConfig()
    p = argparse.ArgumentParser(description="LocalFaceLab 账号管理 CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="查看用户 / 数据库 / 一次性密码文件状态")

    b = sub.add_parser("bootstrap", help="无用户时创建首个管理员（幂等）")
    b.add_argument("--username", default=None, help=f"默认 {cfg.security.bootstrap_username}")

    r = sub.add_parser("reset-password", help="直接重置某用户密码（无需登录）")
    r.add_argument("--username", required=True)
    r.add_argument("--password", required=True)

    c = sub.add_parser("create", help="创建用户")
    c.add_argument("--username", required=True)
    c.add_argument("--password", required=True)
    c.add_argument("--role", default="operator", choices=list(ROLES))

    s = sub.add_parser("set-role", help="修改用户角色")
    s.add_argument("--username", required=True)
    s.add_argument("--role", required=True, choices=list(ROLES))

    d = sub.add_parser("set-disabled", help="停用/启用用户")
    d.add_argument("--username", required=True)
    d.add_argument("--disabled", required=True, choices=["true", "false"])

    args = p.parse_args()
    handlers = {"status": cmd_status, "bootstrap": cmd_bootstrap,
                "reset-password": cmd_reset_password, "create": cmd_create,
                "set-role": cmd_set_role, "set-disabled": cmd_set_disabled}
    try:
        handlers[args.cmd](cfg, args)
    except (ValueError, LookupError) as e:
        print(f"错误: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
