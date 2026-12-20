"""身份分页 / 排序 / 预览（批次 9/23）：repository.query_identities_page 契约守卫。"""
import pytest

from app.core.config import AppConfig
from app.database import session as dbsession
from app.database import repository
from app.database.models import FaceSample, Identity, gen_id, utcnow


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


def _seed(session):
    a = Identity(id=gen_id(), display_name="alice")
    b = Identity(id=gen_id(), display_name="bob")
    c = Identity(id=gen_id(), display_name="charlie")
    session.add_all([a, b, c])
    session.flush()
    for iid, n in ((a.id, 3), (b.id, 1)):
        for _ in range(n):
            session.add(FaceSample(id=gen_id(), identity_id=iid, source_type="upload",
                                   source_ref=None, det_score=0.9, quality_score=0.9,
                                   width=112, height=112,
                                   original_path="samples/x.jpg", aligned_path="samples/y.jpg",
                                   created_at=utcnow()))
    for _ in range(2):   # pending：不应计入任何身份
        session.add(FaceSample(id=gen_id(), identity_id=None, source_type="video",
                               det_score=0.9, quality_score=0.9, width=112, height=112,
                               original_path="pending/x.jpg", aligned_path="pending/y.jpg",
                               created_at=utcnow()))
    session.commit()
    return a, b, c


def test_total_excludes_pending(env):
    s = dbsession.SessionLocal()
    try:
        _seed(s)
        r = repository.query_identities_page(s)
        assert r["total"] == 3
        by = {it["display_name"]: it for it in r["items"]}
        assert by["alice"]["sample_count"] == 3
        assert by["bob"]["sample_count"] == 1
        assert by["charlie"]["sample_count"] == 0
    finally:
        s.close()


def test_sort_orders(env):
    s = dbsession.SessionLocal()
    try:
        _seed(s)
        r = repository.query_identities_page(s, sort_by="name", order="asc")
        assert [it["display_name"] for it in r["items"]] == ["alice", "bob", "charlie"]
        r = repository.query_identities_page(s, sort_by="name", order="desc")
        assert [it["display_name"] for it in r["items"]] == ["charlie", "bob", "alice"]
        r = repository.query_identities_page(s, sort_by="samples", order="desc")
        assert r["items"][0]["display_name"] == "alice"
        assert r["items"][0]["sample_count"] == 3
    finally:
        s.close()


def test_pagination_preview_and_q(env):
    s = dbsession.SessionLocal()
    try:
        _seed(s)
        r = repository.query_identities_page(s, page=1, page_size=2)
        assert len(r["items"]) == 2 and r["total"] == 3
        r2 = repository.query_identities_page(s, page=2, page_size=2)
        assert len(r2["items"]) == 1
        r = repository.query_identities_page(s, q="ali")
        assert r["total"] == 1 and r["items"][0]["display_name"] == "alice"
        r = repository.query_identities_page(s, preview_limit=2)
        alice = next(it for it in r["items"] if it["display_name"] == "alice")
        assert len(alice["preview"]) == 2          # 预览数受 preview_limit 约束
        charlie = next(it for it in r["items"] if it["display_name"] == "charlie")
        assert charlie["preview"] == []
    finally:
        s.close()
