"""备份 / 恢复 round-trip 测试（Phase 6）。

离线测试：使用 FakeFaceService 代替真实模型；依赖 faiss-cpu（已在 requirements 中）。
覆盖：备份 -> 模拟数据丢失（删除库/索引/样本目录）-> 恢复 -> 数据与索引完整；
以及 dry-run（confirm=False）不触碰现有数据。
"""
import hashlib
import shutil

import numpy as np
# import pytest
# pytest.importorskip("faiss", reason="FAISS 未安装，向量索引相关测试跳过")
from sqlalchemy import func, select

from app.core.config import AppConfig
from app.database import session as dbsession
from app.database.models import FaceSample, Identity
from app.models.base import AnalyzedFace, DetectedFace

import pytest

pytest.importorskip("faiss", reason="FAISS 未安装，向量索引相关测试跳过")

from app.search.index_manager import IndexManager
from app.services.backup_service import create_backup, list_backups, restore_backup
from app.services.identity_service import IdentityService
from app.vision.alignment import ARCFACE_112_TEMPLATE
from app.vision.quality import QualityMetrics

DIM = 8


class FakeFaceService:
    """确定性假分析器：embedding = f(图像字节哈希)，接口与 FaceService 一致。"""

    def __init__(self):
        self.active_name = "fake"

    def analyze(self, image_bgr, *, max_num=0, embed=True, pipeline_name=None):
        seed = int(hashlib.sha1(np.ascontiguousarray(image_bgr).tobytes()).hexdigest()[:8], 16)
        rng = np.random.default_rng(seed)
        emb = rng.normal(size=DIM)
        emb = (emb / np.linalg.norm(emb)).astype(np.float32)
        face = DetectedFace(
            bbox=np.array([10, 10, 60, 60], np.float32),
            landmarks5=ARCFACE_112_TEMPLATE.astype(np.float32),
            det_score=0.9,
        )
        q = QualityMetrics(
            det_score=0.9, interocular_px=40.0, sharpness=120.0, brightness=128.0,
            contrast=50.0, yaw_ratio=0.03, roll_deg=1.0, pitch_ratio_dev=0.0,
            score=0.9, warnings=[],
        )
        af = AnalyzedFace(
            face=face,
            aligned=np.zeros((112, 112, 3), np.uint8),
            quality=q,
            embedding=emb if embed else None,
        )
        return "fake", [af]

    def embed_face(self, image_bgr, face):
        _, faces = self.analyze(image_bgr, embed=True)
        af = faces[0]
        return af.aligned, af.embedding, self.active_name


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
    face = FakeFaceService()
    im = IndexManager(cfg)
    svc = IdentityService(cfg, face, im)
    yield cfg, dbsession, svc, im
    if dbsession._engine is not None:
        dbsession._engine.dispose()


def test_backup_restore_roundtrip(env):
    cfg, dbs, svc, im = env
    db = dbs.SessionLocal()

    # 1) 准备数据：1 个身份 + 1 个样本（文件 + embedding + 索引）
    ident = svc.create_identity(db, "Alice")
    img = np.full((80, 80, 3), 10, np.uint8)
    res = svc.add_sample(db, ident.id, img)
    assert len(res["enrolled"]) == 1
    sid = res["enrolled"][0]["sample_id"]
    sample = db.get(FaceSample, sid)
    assert (cfg.data_dir / sample.original_path).exists()
    db.close()
    assert im.count("fake") == 1

    # 2) 备份
    b = create_backup(cfg, None, include_images=True)
    assert b.exists()
    assert list_backups(cfg)[0]["name"] == b.name

    # 3) 模拟数据丢失：删除库文件、样本目录、索引目录（索引缓存仍在内存）
    dbs._engine.dispose()
    dbs._engine = None
    cfg.db_path.unlink(missing_ok=True)
    shutil.rmtree(cfg.samples_dir, ignore_errors=True)
    shutil.rmtree(cfg.indexes_dir, ignore_errors=True)

    # 4) 恢复（confirm=True）；restore 内部会 init_db + indexes.reload()
    res = restore_backup(cfg, b.name, confirm=True, indexes=im)
    assert res["restored"] is True
    assert res["counts_after_restore"]["identities"] == 1
    assert res["counts_after_restore"]["face_samples"] == 1

    # 5) 验证数据完整
    db = dbs.SessionLocal()
    assert (db.scalar(select(func.count()).select_from(Identity)) or 0) == 1
    s = db.get(FaceSample, sid)
    assert s is not None
    assert (cfg.data_dir / s.original_path).exists()
    db.close()
    # 索引从 zip 中的 .faiss 文件恢复（reload 后重新从磁盘加载）
    assert im.count("fake") == 1


def test_restore_dry_run_does_not_touch_data(env):
    cfg, dbs, svc, im = env
    db = dbs.SessionLocal()
    ident = svc.create_identity(db, "Bob")
    svc.add_sample(db, ident.id, np.full((80, 80, 3), 99, np.uint8))
    db.close()

    b = create_backup(cfg, None, include_images=True)

    # dry-run：只解析 manifest 与计数，不替换任何文件
    res = restore_backup(cfg, b.name, confirm=False)
    assert res["dry_run"] is True
    assert res["counts_after_restore"]["identities"] == 1

    db = dbs.SessionLocal()
    assert (db.scalar(select(func.count()).select_from(Identity)) or 0) == 1
    db.close()
