"""repository.audit 调用形式守卫。

背景：audit() 一度被改成 keyword-only 签名（`*`），而 user_service / ingest
用的是位置参数调用，且这两条路径当时无单测覆盖 —— 测试全绿但运行时
TypeError。本文件锁死两种调用形式都必须可用。
"""
import json

import pytest

from app.core.config import AppConfig
from app.database import repository
from app.database import session as dbsession
from app.database.models import AuditLog


@pytest.fixture
def db(tmp_path):
    cfg = AppConfig()
    cfg.data_dir = tmp_path
    cfg.db_path = tmp_path / "database" / "t.sqlite3"
    cfg.samples_dir = tmp_path / "samples"
    cfg.pending_dir = tmp_path / "pending"
    cfg.indexes_dir = tmp_path / "idx"
    cfg.videos_dir = tmp_path / "videos"
    cfg.backups_dir = tmp_path / "backups"
    cfg.exports_dir = tmp_path / "exports"
    cfg.ensure_dirs()
    dbsession.init_db(cfg)
    s = dbsession.SessionLocal()
    yield s
    s.close()
    if dbsession._engine is not None:
        dbsession._engine.dispose()


def test_audit_positional_call(db):
    """user_service / ingest 的调用形式：全位置参数。"""
    repository.audit(db, "t.positional", "user", "u-1", {"k": "v"})
    db.commit()
    row = db.query(AuditLog).filter_by(action="t.positional").one()
    assert row.entity_type == "user"
    assert row.entity_id == "u-1"
    assert json.loads(row.detail) == {"k": "v"}
    assert row.id and row.ts is not None


def test_audit_keyword_call(db):
    """identity_service 的调用形式：关键字参数。"""
    repository.audit(db, "t.keyword", entity_type="identity", entity_id="i-1",
                     detail={"a": 1}, actor="cli")
    db.commit()
    row = db.query(AuditLog).filter_by(action="t.keyword").one()
    assert row.entity_type == "identity"
    assert row.actor == "cli"
    assert json.loads(row.detail) == {"a": 1}


def test_audit_minimal_call(db):
    repository.audit(db, "t.minimal")
    db.commit()
    row = db.query(AuditLog).filter_by(action="t.minimal").one()
    assert row.detail is None
