import hashlib

import numpy as np
# import pytest
# pytest.importorskip("faiss", reason="FAISS 未安装，向量索引相关测试跳过")

from app.core.config import AppConfig
from app.database import session as dbsession
from app.database.models import FaceEmbedding, FaceSample, Identity
from app.models.base import AnalyzedFace, DetectedFace

import pytest

pytest.importorskip("faiss", reason="FAISS 未安装，向量索引相关测试跳过")

from app.search.index_manager import IndexManager
from app.search.search_engine import SearchEngine
from app.services.identity_service import IdentityService
from app.vision.alignment import ARCFACE_112_TEMPLATE
from app.vision.quality import QualityMetrics

DIM = 8


class FakeFaceService:
    """Same interface as FaceService, deterministic embeddings from image content."""

    def __init__(self):
        self.active_name = "fake"

    def _emb(self, image_bgr):
        seed = int(hashlib.sha1(np.ascontiguousarray(image_bgr).tobytes()).hexdigest()[:8], 16)
        e = np.random.default_rng(seed).normal(size=DIM)
        return (e / np.linalg.norm(e)).astype(np.float32)

    def analyze(self, image_bgr, *, max_num=0, embed=True, pipeline_name=None):
        face = DetectedFace(bbox=np.array([10, 10, 60, 60], np.float32),
                            landmarks5=ARCFACE_112_TEMPLATE.astype(np.float32), det_score=0.9)
        q = QualityMetrics(det_score=0.9, interocular_px=40.0, sharpness=120.0, brightness=128.0,
                           contrast=50.0, yaw_ratio=0.03, roll_deg=1.0, pitch_ratio_dev=0.0,
                           score=0.9, warnings=[])
        af = AnalyzedFace(face=face, aligned=np.zeros((112, 112, 3), np.uint8), quality=q,
                          embedding=self._emb(image_bgr) if embed else None)
        return "fake", [af]

    def embed_face(self, image_bgr, face):
        _, faces = self.analyze(image_bgr, embed=True)
        return faces[0].aligned, faces[0].embedding, self.active_name


@pytest.fixture
def env(tmp_path):
    cfg = AppConfig()
    cfg.data_dir = tmp_path
    cfg.db_path = tmp_path / "database" / "t.sqlite3"   # 隔离：否则会复用仓库真实 data/ 下的库
    cfg.samples_dir = tmp_path / "samples"
    cfg.pending_dir = tmp_path / "pending"
    cfg.indexes_dir = tmp_path / "idx"
    cfg.videos_dir = tmp_path / "videos"
    for p in (cfg.samples_dir, cfg.pending_dir, cfg.indexes_dir, cfg.videos_dir):
        p.mkdir(parents=True)
    dbsession.init_db(cfg)
    im = IndexManager(cfg)
    svc = IdentityService(cfg, FakeFaceService(), im)
    yield cfg, dbsession.SessionLocal(), svc, im
    if getattr(dbsession, "_engine", None) is not None:
        dbsession._engine.dispose()


def test_enroll_assign_delete_cascade(env):
    cfg, db, svc, im = env
    img1 = np.full((80, 80, 3), 10, np.uint8)
    ident = svc.create_identity(db, "Alice")
    res = svc.add_sample(db, ident.id, img1)
    assert len(res["enrolled"]) == 1
    sid = res["enrolled"][0]["sample_id"]
    assert im.count("fake") == 1
    e = db.query(FaceEmbedding).filter_by(sample_id=sid).one()
    assert e.model_id == "fake" and e.index_key is not None
    assert (cfg.data_dir / e.sample.original_path).exists()
    orig_path = cfg.data_dir / e.sample.original_path

    img2 = np.full((80, 80, 3), 200, np.uint8)
    pend = svc.create_pending(db, img2, source_type="test")
    pid = pend["created"][0]["sample_id"] if "created" in pend else pend["enrolled"][0]["sample_id"]
    assert db.get(FaceSample, pid).identity_id is None
    svc.assign_sample(db, pid, ident.id)
    assert db.get(FaceSample, pid).identity_id == ident.id

    svc.delete_sample(db, sid)
    assert db.query(FaceEmbedding).filter_by(sample_id=sid).count() == 0
    assert im.count("fake") == 1
    assert not orig_path.exists()

    svc.delete_identity(db, ident.id)
    assert db.get(Identity, ident.id) is None
    assert db.query(FaceSample).filter_by(id=pid).count() == 0  # FK cascade
    assert im.count("fake") == 0


def test_search_open_set(env):
    cfg, db, svc, im = env
    imgA = np.full((80, 80, 3), 10, np.uint8)
    imgB = np.full((80, 80, 3), 200, np.uint8)
    a = svc.create_identity(db, "A")
    b = svc.create_identity(db, "B")
    svc.add_sample(db, a.id, imgA)
    svc.add_sample(db, b.id, imgB)
    se = SearchEngine(cfg, im)

    eA = (db.query(FaceEmbedding).join(FaceSample)
          .filter(FaceSample.identity_id == a.id).one().vector)
    vecA = np.frombuffer(eA, np.float32)
    res = se.search(db, "fake", vecA)
    assert res["decision"] == "matched"
    assert res["candidates"][0]["identity_id"] == a.id
    assert abs(res["candidates"][0]["score"] - 1.0) < 1e-4

    # vector orthogonal to both gallery templates -> no_match
    v = np.random.default_rng(7).normal(size=DIM)
    eB = (db.query(FaceEmbedding).join(FaceSample)
          .filter(FaceSample.identity_id == b.id).one().vector)
    vA = np.frombuffer(eA, np.float32)
    vB = np.frombuffer(eB, np.float32)
    u = v - (v @ vA) * vA - (v @ vB) * vB
    u = u / np.linalg.norm(u)
    assert se.search(db, "fake", u)["decision"] == "no_match"
