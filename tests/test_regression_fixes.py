"""本次代码审计各修复点的回归守卫（非迁移部分）。"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from app.core.config import AppConfig
from app.database import repository
from app.database import session as dbsession
from app.database.models import FaceEmbedding, FaceSample, gen_id
from app.models.registry import ModelRegistry
from app.search.index_manager import IndexManager
from app.services.model_service import ModelService

ROOT = Path(__file__).resolve().parents[1]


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


def test_appconfig_rejects_duplicate_yaml_keys(tmp_path):
    p = tmp_path / "dup.yaml"
    p.write_text("api:\n  port: 8000\nstorage:\n  db_path: a\nstorage:\n  backups_dir: b\n",
                 encoding="utf-8")
    with pytest.raises(ValueError, match="配置项重复定义"):
        AppConfig(models_yaml=p)


def test_models_yaml_storage_is_complete():
    cfg = AppConfig()
    import yaml
    d = yaml.safe_load(cfg.models_cfg_path.read_text(encoding="utf-8"))
    assert set(d["storage"]) == {"db_path", "samples_dir", "pending_dir", "indexes_dir",
                                 "videos_dir", "backups_dir", "exports_dir"}
    assert cfg.backups_dir.name == "backups" and cfg.indexes_dir.name == "indexes"


def test_registry_builds_fake_pipeline_and_rejects_unknown():
    cfg = AppConfig()
    reg = ModelRegistry(cfg)
    pipe = reg.build_pipeline("fake")
    assert pipe.model_id == "fake"
    assert reg.build_pipeline("fake") is pipe         # 缓存复用
    faces = pipe.analyze(np.zeros((160, 160, 3), np.uint8), embed=True)
    assert faces and faces[0].embedding is not None
    assert abs(float(np.linalg.norm(faces[0].embedding)) - 1.0) < 1e-4
    assert faces[0].landmarks5.shape == (5, 2)       # AnalyzedFace 几何代理
    with pytest.raises(ValueError, match="unknown pipeline"):
        reg.build_pipeline("__nope__")


def test_index_manager_ready_consistent(env):
    im = IndexManager(env)
    assert im.ready("m") is False
    v = np.asarray([[1.0, 0.0]], np.float32)
    im.add("m", np.asarray([1], np.int64), v)
    assert im.ready("m") is True
    assert im.consistent("m", 1) is True
    assert im.consistent("m", 2) is False


def test_model_service_info_reports_ready_and_consistent(env):
    """修复前 IndexManager 无 ready/consistent，info 的异常被吞掉，两字段恒为 None。"""
    im = IndexManager(env)
    im.add("fake", np.asarray([1], np.int64), np.asarray([[1.0, 0.0]], np.float32))
    db = dbsession.SessionLocal()
    try:
        db.add(FaceSample(id="s1", identity_id=None, original_path="x.jpg", source_type="upload"))
        db.add(FaceEmbedding(id=gen_id(), sample_id="s1", model_id="fake",
                             dim=2, index_key=1, vector=np.zeros(2, np.float32).tobytes()))
        db.commit()
        pipe = ModelRegistry(env).build_pipeline("fake")
        face = SimpleNamespace(active_name="fake", active_pipeline_obj=lambda: pipe)
        info = ModelService(env, face, im).info(db, "fake")
        assert info["index_ready"] is True
        assert info["consistent"] is True
        assert info["embeddings"] == 1
    finally:
        db.close()


def test_next_index_key_is_unique_across_sessions(env):
    s1 = dbsession.SessionLocal()
    s2 = dbsession.SessionLocal()
    try:
        keys = [repository.next_index_key(s1 if i % 2 == 0 else s2) for i in range(20)]
        assert len(set(keys)) == 20
    finally:
        s1.close(); s2.close()


def test_next_index_key_recovers_when_counter_is_behind(env):
    """恢复备份/手工导入带来更大 index_key 时，不能撞唯一约束。"""
    db = dbsession.SessionLocal()
    try:
        db.add(FaceSample(id="s-big", identity_id=None, original_path="x.jpg",
                          source_type="upload"))
        db.add(FaceEmbedding(id=gen_id(), sample_id="s-big", model_id="fake",
                             dim=2, index_key=9001, vector=np.zeros(2, np.float32).tobytes()))
        db.commit()
        assert repository.next_index_key(db) > 9001
    finally:
        db.close()


def test_serve_rejects_sibling_directory_prefix(env):
    """路径校验必须是路径级相对性，而非字符串前缀。"""
    from fastapi import HTTPException
    from app.api.v1 import _serve
    sibling = env.data_dir.parent / (env.data_dir.name + "-evil")
    sibling.mkdir(parents=True, exist_ok=True)
    (sibling / "evil.jpg").write_bytes(b"not an image")
    db = dbsession.SessionLocal()
    try:
        db.add(FaceSample(id="s-esc", identity_id=None,
                          original_path="../" + sibling.name + "/evil.jpg",
                          source_type="upload"))
        db.commit()
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(cfg=env)))
        with pytest.raises(HTTPException) as e:
            _serve(request, db, "s-esc", aligned=False)
        assert e.value.status_code == 404
    finally:
        db.close()


def test_check_tree_passes():
    r = subprocess.run([sys.executable, "scripts/check_tree.py", "."],
                       cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout[-800:]
