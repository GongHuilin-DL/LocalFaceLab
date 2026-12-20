"""审计表达式：解析语义 + 端到端查询 + 排序/分组 + 裸词模糊（批次 23）。"""
import pytest

from app.core.config import AppConfig
from app.database import session as dbsession
from app.database import repository


@pytest.fixture
def env(tmp_path):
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
    yield cfg
    if getattr(dbsession, "_engine", None) is not None:
        dbsession._engine.dispose()


def test_expr_parse_errors():
    from app.database.repository import parse_audit_expr
    assert parse_audit_expr("action=identity.create") is not None
    with pytest.raises(ValueError):
        parse_audit_expr("action >> x")            # 未知运算符
    with pytest.raises(ValueError):
        parse_audit_expr("foo = 1")                # 未知字段
    with pytest.raises(ValueError):
        parse_audit_expr("action=1 and (actor=admin")   # 括号不闭合
    with pytest.raises(ValueError):
        parse_audit_expr("action=1 garbage here")  # 无法解析的片段
    with pytest.raises(ValueError):
        parse_audit_expr("action=")                # 批次 23：悬空运算符 → ValueError（不再 IndexError）


def test_expr_query_end2end(env):
    session = dbsession.SessionLocal()
    try:
        repository.audit(session, "identity.create", "identity", "A", actor="admin")
        repository.audit(session, "sample.delete", "sample", "S1", actor="op")
        repository.audit(session, "sample.assign", "sample", "S2", actor="op")
        session.commit()

        _, n = repository.query_audit(session, expr="action~=sample and actor=op")
        assert n == 2
        _, n = repository.query_audit(session, expr="actor=op entity_type=sample")  # 隐式 AND
        assert n == 2
        _, n = repository.query_audit(session, expr="entity_type=identity")
        assert n == 1
        _, n = repository.query_audit(
            session, expr="(actor=admin or action~=assign) and not action=identity.create")
        # 语义裁定（批次 23）：OR 命中 {identity.create/admin, sample.assign/op}，
        # NOT action=identity.create 再排除前者 → 仅剩 sample.assign，期望 1。
        # （批次 11 原断言写 2 是作者笔误：把将被 NOT 排除的那行也计入了。）
        assert n == 1
        # 判别用例：验证 NOT 真在生效（若解析器忽略 not，这里会得到 2）
        _, n = repository.query_audit(session, expr="actor=op and not action=sample.assign")
        assert n == 1
        # 裸词模糊（批次 23）：审计搜索框可直接输任意词
        _, n = repository.query_audit(session, expr="sample")   # action / entity_type 命中
        assert n == 2
        _, n = repository.query_audit(session, expr="admin")    # actor 命中
        assert n == 1
        _, n = repository.query_audit(session, expr="ts>=2020-01-01")
        assert n == 3
        _, n = repository.query_audit(session, expr="ts<2020-01-01")
        assert n == 0

        rows, _ = repository.query_audit(session, sort_by="action", order="asc")
        assert rows[0].action == "identity.create"
        rows, _ = repository.query_audit(session, sort_by="action", order="desc")
        assert rows[0].action == "sample.delete"

        groups = repository.audit_group_counts(session, "actor")
        assert groups[0] == {"key": "op", "count": 2}
        assert {"key": "admin", "count": 1} in groups
    finally:
        session.close()
