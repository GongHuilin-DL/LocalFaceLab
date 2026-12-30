"""跨模型特征迁移（reextract）回归测试。

覆盖原先被"假绿测试"掩盖的三类致命问题：
1. 特征写进 embedder_id 命名空间，而识别/比对/聚类按管线名查索引 → 迁移后仍 index_empty；
2. _read_aligned_image 只在 samples_dir 顶层 glob，真实布局在 <identity_id>/ 子目录 → 全部 skipped_nofile；
3. limit 按全部样本数判定，大库重复执行到第二批就永久报错。
另覆盖历史命名空间重挂、索引同步失败可见、未知管线 400 语义。
"""
from __future__ import annotations

import hashlib
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from app.core.config import AppConfig
from app.database import session as dbsession
from app.database.models import FaceEmbedding, FaceSample, Identity, gen_id, utcnow
from app.models.registry import ModelRegistry
from app.search.index_manager import IndexManager
from app.search.search_engine import SearchEngine
from app.services.cluster_service import ClusterService

PIPELINE = "fake"          # 目标管线名（特征命名空间）
LEGACY = "fake-emb"        # 旧版错误使用的 embedder.model_id
DIM = 4


class _Emb:
    model_id = LEGACY
    embedding_dim = DIM

    def extract_aligned(self, img):
        seed = int(hashlib.sha1(np.ascontiguousarray(img).tobytes()).hexdigest()[:8], 16)
        v = np.random.default_rng(seed).normal(size=DIM)
        return (v / np.linalg.norm(v)).astype(np.float32)


class _Pipe:
    model_id = PIPELINE
    embedder = _Emb()


@pytest.fixture
def env(tmp_path):
    cfg = AppConfig()
    cfg.data_dir = tmp_path
    cfg.db_path = tmp_path / "database" / "t.sqlite3"
    cfg.samples_dir = tmp_path / "samples"
    cfg.pending_dir = tmp_path / "samples" / "_pending"
    cfg.indexes_dir = tmp_path / "idx"
    cfg.videos_dir = tmp_path / "videos"
    cfg.backups_dir = tmp_path / "backups"
    cfg.exports_dir = tmp_path / "exports"
    cfg.ensure_dirs()
    dbsession.init_db(cfg)
    yield cfg
    if getattr(dbsession, "_engine", None) is not None:
        dbsession._engine.dispose()


def _svc(cfg, indexes=None, faces=None):
    return ClusterService(cfg, faces, None, indexes or IndexManager(cfg))


def _make_sample(session, cfg, identity_id, *, with_files=True, model_id=None,
                 index_key=None, vec=None):
    """按 IdentityService._store_face 的真实布局造样本。"""
    sid = gen_id()
    folder = (cfg.samples_dir / identity_id) if identity_id else cfg.pending_dir
    folder.mkdir(parents=True, exist_ok=True)
    rel_o = (folder / f"{sid}.jpg").relative_to(cfg.data_dir).as_posix()
    rel_a = (folder / f"{sid}.aligned.jpg").relative_to(cfg.data_dir).as_posix()
    if with_files:
        cv2.imwrite(str(cfg.data_dir / rel_o), np.full((80, 80, 3), 30, np.uint8))
        cv2.imwrite(str(cfg.data_dir / rel_a), np.full((112, 112, 3), 128, np.uint8))
    session.add(FaceSample(id=sid, identity_id=identity_id, original_path=rel_o,
                           aligned_path=rel_a, source_type="upload", det_score=0.9,
                           quality_score=0.9, created_at=utcnow()))
    if model_id:
        v = np.asarray(vec if vec is not None else np.full(DIM, 0.5), np.float32)
        session.add(FaceEmbedding(id=gen_id(), sample_id=sid, model_id=model_id,
                                  dim=int(v.shape[0]), index_key=index_key,
                                  vector=v.tobytes(), created_at=utcnow()))
    session.commit()
    return sid


def test_reextract_writes_pipeline_namespace_and_finds_real_files(env):
    """真实子目录布局 + 管线名命名空间；迁移后 1:N 检索必须能命中。"""
    cfg = env
    im = IndexManager(cfg)
    svc = _svc(cfg, im)
    session = dbsession.SessionLocal()
    try:
        ident = Identity(id=gen_id(), display_name="被迁移者")
        session.add(ident)
        session.commit()
        sid1 = _make_sample(session, cfg, ident.id)
        _make_sample(session, cfg, ident.id)

        res = svc.reextract(session, PIPELINE, pipe=_Pipe())
        assert res["processed"] == 2, res
        assert res["skipped_nofile"] == 0, res
        assert res["model_id"] == PIPELINE and res["index_synced"] is True
        rows = session.query(FaceEmbedding).filter_by(model_id=PIPELINE).all()
        assert len(rows) == 2 and all(r.dim == DIM for r in rows)
        assert session.query(FaceEmbedding).filter_by(model_id=LEGACY).count() == 0
        assert im.count(PIPELINE) == 2 and im.count(LEGACY) == 0

        # 关键回归：识别按管线名取索引，迁移结果必须真的可检索（不再 index_empty）
        vec = np.frombuffer(rows[0].vector, np.float32)
        out = SearchEngine(cfg, im).search(session, PIPELINE, vec)
        assert out["decision"] == "matched", out
        assert out["candidates"][0]["identity_id"] == ident.id
        assert sid1 in [r.sample_id for r in rows]
    finally:
        session.close()


def test_reextract_rehomes_legacy_embedder_namespace(env):
    """旧版写入 embedder-id 空间的僵尸特征，重挂到管线名后应可检索。"""
    cfg = env
    im = IndexManager(cfg)
    svc = _svc(cfg, im)
    session = dbsession.SessionLocal()
    try:
        ident = Identity(id=gen_id(), display_name="历史数据")
        session.add(ident)
        session.commit()
        sid = _make_sample(session, cfg, ident.id, model_id=LEGACY, index_key=9001)
        im.add(LEGACY, np.asarray([9001], np.int64),
               np.asarray([np.full(DIM, 0.5)], np.float32))

        # 无新特征需要提取（样本已在管线名空间里"存在"了吗？没有 → 会重新提取）
        res = svc.reextract(session, PIPELINE, pipe=_Pipe())
        assert res["rehomed"] == 1, res
        assert res["index_synced"] is True
        rows = session.query(FaceEmbedding).filter_by(model_id=PIPELINE).all()
        assert len(rows) >= 1 and any(r.sample_id == sid for r in rows)
        assert session.query(FaceEmbedding).filter_by(model_id=LEGACY).count() == 0
        assert im.count(PIPELINE) >= 1
        assert im.count(LEGACY) == 0
    finally:
        session.close()


def test_reextract_limit_counts_only_pending_samples(env):
    """已迁移的样本不应挤占单次上限；重复执行直到新增=0 必须可达。"""
    cfg = env
    im = IndexManager(cfg)
    svc = _svc(cfg, im)
    session = dbsession.SessionLocal()
    try:
        ident = Identity(id=gen_id(), display_name="分批")
        session.add(ident)
        session.commit()
        for k in (1, 2):
            _make_sample(session, cfg, ident.id, model_id=PIPELINE, index_key=k)
        _make_sample(session, cfg, ident.id)
        # 已有特征在真实系统里必然已入索引
        im.add(PIPELINE, np.asarray([1, 2], np.int64),
               np.asarray([np.full(DIM, 0.5), np.full(DIM, 0.5)], np.float32))

        res = svc.reextract(session, PIPELINE, pipe=_Pipe(), limit=1)
        assert res["processed"] == 1 and res["skipped_have"] == 2, res
        res2 = svc.reextract(session, PIPELINE, pipe=_Pipe(), limit=1)
        assert res2["processed"] == 0 and res2["skipped_have"] == 3
        assert im.count(PIPELINE) == 3
    finally:
        session.close()


def test_reextract_reports_index_sync_failure(env):
    class _BoomIndexes:
        def remove(self, *a, **k): raise RuntimeError("faiss down")
        def add(self, *a, **k): raise RuntimeError("faiss down")
        def save(self, *a, **k): pass
        def count(self, *a, **k): return 1
        def drop(self, *a, **k): pass

    cfg = env
    svc = _svc(cfg, _BoomIndexes())
    session = dbsession.SessionLocal()
    try:
        ident = Identity(id=gen_id(), display_name="索引异常")
        session.add(ident)
        session.commit()
        _make_sample(session, cfg, ident.id)
        res = svc.reextract(session, PIPELINE, pipe=_Pipe())
        assert res["index_synced"] is False and "faiss down" in (res["index_error"] or "")
        assert res["processed"] == 1       # DB 已写，错误必须显式可见
    finally:
        session.close()


def test_reextract_unknown_pipeline_raises_value_error(env):
    """未知管线必须是 ValueError（API 映射 400，而不是 500）。"""
    cfg = env
    faces = SimpleNamespace(registry=ModelRegistry(cfg), active_name="fake")
    svc = _svc(cfg, IndexManager(cfg), faces)
    session = dbsession.SessionLocal()
    try:
        with pytest.raises(ValueError):
            svc.reextract(session, "__no_such_pipeline__")
    finally:
        session.close()


def test_resolve_model_id_uses_active_pipeline_name(env):
    cfg = env
    faces = SimpleNamespace(active_name="buffalo_l",
                            active_pipeline_obj=lambda: _Pipe())
    svc = _svc(cfg, IndexManager(cfg), faces)
    session = dbsession.SessionLocal()
    try:
        assert svc._resolve_model_id(session, None) == "buffalo_l"
        assert svc._resolve_model_id(session, "explicit") == "explicit"
    finally:
        session.close()
