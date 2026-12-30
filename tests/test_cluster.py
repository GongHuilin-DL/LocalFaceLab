"""聚类服务测试：纯函数聚类、视频批次 commit、全库 merge 建议 + commit、reextract。

模型语义备注：FaceSample 没有 status 列——
  pending = identity_id IS NULL；active = identity_id IS NOT NULL。
"""
import numpy as np
import pytest
from sqlalchemy import select
from uuid import uuid4 as _uuid4

from app.core.config import AppConfig
from app.database import session as dbsession
from app.database.models import FaceEmbedding, FaceSample, Identity, gen_id
from app.services.cluster_service import ClusterService, cluster_vectors

MODEL = "m-test"


class _FakeEmbedder:
    model_id = "fake-emb"

    def extract_aligned(self, img):
        return np.full((4,), 0.5, dtype=np.float32)


class _FakePipeline:
    embedder = _FakeEmbedder()


class _FakeIndexes:
    """与 IndexManager 同签名的记录型替身（add 必须接受 vectors 第 3 参数）。"""
    def __init__(self):
        self.added, self.saved, self.removed, self.dropped = [], [], [], []

    def add(self, mid, keys, vectors=None):
        self.added.append((mid, list(keys)))

    def remove(self, mid, keys):
        self.removed.append((mid, list(keys)))

    def save(self, mid):
        self.saved.append(mid)

    def count(self, mid):
        return sum(len(k) for m, k in self.added if m == mid)

    def drop(self, mid):
        self.dropped.append(mid)

    def __getattr__(self, name):
        return lambda *a, **k: None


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


@pytest.fixture
def svc(env):
    from app.services.identity_service import IdentityService
    ident = IdentityService(env, None, _FakeIndexes())
    return ClusterService(env, None, ident, _FakeIndexes())


_K = {"n": 0}


# def _mk_sample(session, identity_id=None, source_type="upload", source_ref=None):
#     """identity_id=None → pending；给定 → active（模型无 status 列）。"""
#     _K["n"] += 1
#     s = FaceSample(id=gen_id(), identity_id=identity_id,
#                    source_type=source_type, source_ref=source_ref,
#                    det_score=0.9, quality_score=0.9)
#     session.add(s)
#     session.commit()
#     return s

def _mk_sample(session, identity_id=None, source_type="upload", source_ref=None,
               original_path="tests/_fake/sample.jpg", aligned_path=None):
    s = FaceSample(
        id=_uuid4().hex,
        identity_id=identity_id,
        original_path=original_path,       # ← 补上，非空即可通过 NOT NULL
        aligned_path=aligned_path,
        source_type=source_type,
        source_ref=source_ref,
        width=0, height=0,
        det_score=0.9, quality_score=0.9,
    )
    session.add(s)
    session.commit()
    return s


def _mk_emb(session, sample_id, vec):
    _K["n"] += 1
    e = FaceEmbedding(id=gen_id(), sample_id=sample_id, model_id=MODEL,
                      dim=int(vec.shape[0]), index_key=_K["n"],
                      vector=vec.astype(np.float32).tobytes())
    session.add(e)
    session.commit()
    return e


def _vecs(n=3, base=None, jitter=0.01, seed=1):
    rng = np.random.default_rng(seed)
    b = rng.normal(size=8) if base is None else np.asarray(base, np.float32)
    out = [b + rng.normal(scale=jitter, size=8) for _ in range(n)]
    return np.stack([v / np.linalg.norm(v) for v in out]).astype(np.float32)


def _ortho_pair(seed=1):
    """构造一对近似正交的 8 维单位向量（保证跨簇相似度 ≈ 0，测试稳定）。"""
    rng = np.random.default_rng(seed)
    while True:
        u = rng.normal(size=8)
        w = rng.normal(size=8)
        u = u / np.linalg.norm(u)
        w = w - (w @ u) * u
        w = w / np.linalg.norm(w)
        if abs(float(u @ w)) < 0.05:
            return u, w


def _third_ortho(u, w, seed=9):
    rng = np.random.default_rng(seed)
    z = rng.normal(size=8)
    z = z - (z @ u) * u - (z @ w) * w
    return (z / np.linalg.norm(z)).astype(np.float32)


def test_cluster_vectors_two_groups_plus_noise():
    u, w = _ortho_pair(1)
    v = np.vstack([_vecs(n=3, base=u),
                   _vecs(n=2, base=w),
                   _third_ortho(u, w)[None, :]])
    labels = cluster_vectors(v, sim_threshold=0.55, min_size=2)
    assert int(labels[5]) == -1                       # 单样本 → 噪声
    assert len(set(labels[:3].tolist())) == 1         # 簇 A 内一致
    assert len(set(labels[3:5].tolist())) == 1        # 簇 B 内一致
    assert labels[0] != labels[3]                     # 两簇不同


def test_video_cluster_and_commit(svc, env):
    session = dbsession.SessionLocal()
    try:
        u, w = _ortho_pair(2)
        for vec in list(_vecs(n=3, base=u)) + list(_vecs(n=2, base=w)):
            s = _mk_sample(session, source_type="video", source_ref="vid1")   # identity_id=None → pending
            _mk_emb(session, s.id, vec)
        s_noise = _mk_sample(session, source_type="video", source_ref="vid1")
        _mk_emb(session, s_noise.id, _third_ortho(u, w))

        out = svc.cluster_video(session, video_id="vid1", model_id=MODEL)
        assert out["stats"]["n_samples"] == 6
        assert out["stats"]["n_clusters"] == 2
        assert out["stats"]["n_noise"] == 1

        other = svc.identities.create_identity(session, "已有身份")
        g0, g1 = out["groups"][0], out["groups"][1]
        big, small = (g0, g1) if g0["size"] >= g1["size"] else (g1, g0)
        res = svc.commit_video(session, [
            {"action": "create", "sample_ids": big["sample_ids"],
             "display_name": "视频人物1"},
            {"action": "assign", "sample_ids": small["sample_ids"],
             "identity_id": other.id},
            {"action": "discard", "sample_ids": out["noise"]["sample_ids"]},
        ])
        assert all(r["ok"] for r in res), res

        new_id = [r for r in res if r["action"] == "create"][0]["identity_id"]
        assert session.query(FaceSample).filter_by(identity_id=new_id).count() == 3
        assert session.query(FaceSample).filter_by(identity_id=other.id).count() == 2
        # pending 口径：identity_id IS NULL
        assert session.query(FaceSample).filter_by(identity_id=None).count() == 0
    finally:
        session.close()


def test_global_cluster_merge_suggestion_and_commit(svc, env):
    session = dbsession.SessionLocal()
    try:
        u, w = _ortho_pair(3)
        idA = svc.identities.create_identity(session, "张三")
        idB = svc.identities.create_identity(session, "李四")
        for vec in _vecs(n=3, base=u):
            _mk_emb(session, _mk_sample(session, identity_id=idA.id).id, vec)
        for vec in _vecs(n=2, base=u):
            _mk_emb(session, _mk_sample(session, identity_id=idB.id).id, vec)
        idC = svc.identities.create_identity(session, "王五")
        for vec in _vecs(n=2, base=w):
            _mk_emb(session, _mk_sample(session, identity_id=idC.id).id, vec)

        out = svc.cluster_global(session, model_id=MODEL)
        conflicts = [g for g in out["groups"] if g["conflict"]]
        assert len(conflicts) == 1
        names = {p["display_name"] for p in conflicts[0]["identity_breakdown"]}
        assert names == {"张三", "李四"}
        sug = [s for s in out["suggestions"] if s["kind"] == "merge"]
        assert len(sug) == 1
        assert sug[0]["dst_identity_id"] == idA.id       # 样本多的一方为主
        assert sug[0]["src_identity_id"] == idB.id

        res = svc.commit_global(session, [
            {"action": "merge", "src_identity_id": idB.id, "dst_identity_id": idA.id},
        ])
        assert res[0]["ok"], res
        moved = res[0].get("moved_samples")              # 可选契约字段：存在则必须正确
        assert moved is None or moved == 2
        # 数据库状态为准：B 被删除、其 2 张样本并入 A
        assert session.get(Identity, idB.id) is None
        assert session.query(FaceSample).filter_by(identity_id=idA.id).count() == 5
    finally:
        session.close()


def test_global_cluster_split_hint(svc, env):
    session = dbsession.SessionLocal()
    try:
        u, w = _ortho_pair(4)
        idA = svc.identities.create_identity(session, "混入身份")
        for base, n in ((u, 3), (w, 2)):
            for vec in _vecs(n=n, base=base):
                _mk_emb(session, _mk_sample(session, identity_id=idA.id).id, vec)
        out = svc.cluster_global(session, model_id=MODEL)
        assert out["stats"]["n_clusters"] == 2
        hints = [h for h in out["split_hints"] if h["identity_id"] == idA.id]
        assert len(hints) == 1
        assert sorted(hints[0]["group_labels"]) == [0, 1]
        assert all(not g["conflict"] for g in out["groups"])
    finally:
        session.close()


def test_reextract_fake_pipeline(svc, env):
    """迁移契约：特征命名空间 = 管线名，索引同步调用签名与 IndexManager 一致。"""
    import cv2
    session = dbsession.SessionLocal()
    try:
        idA = svc.identities.create_identity(session, "迁移测试")
        for _ in range(2):
            s = _mk_sample(session, identity_id=idA.id)
            img = np.full((112, 112, 3), 128, np.uint8)
            cv2.imwrite(str(env.samples_dir / f"{s.id}_aligned.jpg"), img)
        fake_idx = svc.indexes
        res = svc.reextract(session, "fake", pipe=_FakePipeline())
        assert res["processed"] == 2 and res["failed"] == []
        assert res["model_id"] == "fake"          # 不是 embedder_id "fake-emb"
        assert res["index_synced"] is True
        assert fake_idx.added and all(m == "fake" for m, _ in fake_idx.added)
        assert sum(len(k) for _, k in fake_idx.added) >= 2
        rows = session.query(FaceEmbedding).filter_by(model_id="fake").all()
        assert len(rows) == 2 and all(r.dim == 4 for r in rows)
        res2 = svc.reextract(session, "fake", pipe=_FakePipeline())
        assert res2["skipped_have"] == 2 and res2["processed"] == 0
        res3 = svc.reextract(session, "fake", pipe=_FakePipeline(), overwrite=True)
        assert res3["processed"] == 2
        assert fake_idx.removed and fake_idx.removed[-1][0] == "fake"
    finally:
        session.close()
