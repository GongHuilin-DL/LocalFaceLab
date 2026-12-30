"""视频任务取消契约（批次 8/18/23）：排队取消 / 运行中取消 / 终态幂等 / 正常完成对账。

不依赖 insightface：faces / identities 用桩替身，只验证 task_service + ingest 的
取消状态机与 result 对账字段（含 sample_ids）。视频用 cv2 合成（无编码器则跳过）。
"""
import threading
import time

import cv2
import numpy as np
import pytest

from app.core.config import AppConfig
from app.database import session as dbsession
from app.database.models import TaskRecord
from app.services.ingest_service import IngestService
from app.services.task_service import TaskService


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


class _FakeQuality:
    det_score = 0.9
    score = 0.9


class _FakeFace:
    bbox = [0, 0, 10, 10]
    landmarks5 = [[0.0, 0.0]] * 5
    det_score = 0.9
    quality = _FakeQuality()


class _FakeFaces:
    def analyze(self, frame, embed=False):
        return [], [_FakeFace()]

    def embed_face(self, frame, face):
        return (np.zeros((112, 112, 3), np.uint8), np.ones(512, np.float32), "fake_model")


class _FakeIdentities:
    quality_kwargs = {}

    def __init__(self):
        self.added = []

    def add_pending_face(self, db, frame, face, aligned, emb, mid, q, **kw):
        sid = f"S{len(self.added) + 1}"
        self.added.append(sid)
        return type("Row", (), {"id": sid})()


def _make_video(cfg, frames):
    p = cfg.videos_dir / "t.avi"
    w = cv2.VideoWriter(str(p), cv2.VideoWriter_fourcc(*"MJPG"), 10, (64, 64))
    if not w.isOpened():
        pytest.skip("环境缺少 MJPG 编码器")
    for _ in range(frames):
        w.write(np.zeros((64, 64, 3), np.uint8))
    w.release()
    return p


def _wait_status(task_id, statuses, timeout=10.0):
    dl = dbsession.SessionLocal()
    try:
        deadline = time.time() + timeout
        while time.time() < deadline:
            # 同一 session 的 identity map 会缓存 TaskRecord（expire_on_commit=False），
            # 不 expire 就永远看不到后台线程提交的状态变化。
            dl.expire_all()
            t = dl.get(TaskRecord, task_id)
            if t is not None and t.status in statuses:
                return t
            time.sleep(0.05)
        raise AssertionError(f"任务未到达终态 {statuses}")
    finally:
        dl.close()


def test_video_completes_with_sample_ids(env):
    vpath = _make_video(env, 6)
    tasks = TaskService(env)
    svc = IngestService(env, _FakeFaces(), _FakeIdentities(), tasks)
    s = dbsession.SessionLocal()
    try:
        tid = svc.import_video(s, vpath.read_bytes(), "t.avi", interval_s=0.5, max_frames=6)
    finally:
        s.close()
    t = _wait_status(tid, ("done", "error"))
    assert t.status == "done", t.error
    r = t.result
    assert r["frames_processed"] >= 1
    assert len(r["sample_ids"]) == r["pending_faces"]   # 对账：sample_ids 与 pending 一一对应
    tasks.shutdown()


def test_cancel_while_queued_never_starts(env):
    vpath = _make_video(env, 4)
    tasks = TaskService(env)
    svc = IngestService(env, _FakeFaces(), _FakeIdentities(), tasks)
    s = dbsession.SessionLocal()
    try:
        t = tasks.create(s, "video_import", {"path": str(vpath)})
        res = svc.request_cancel(t.id)                  # 确定处于 queued
        assert res["ok"] is True and res["status"] == "cancelled"
        # 批次 18 守卫①：之后照常 submit，runner 也不应启动，终态保持 cancelled
        tasks.submit(t.id, svc._video_runner)
    finally:
        s.close()
    t2 = _wait_status(t.id, ("cancelled",))
    assert t2.result["cancelled"] is True
    assert t2.result["sample_ids"] == []
    tasks.shutdown()


def test_cancel_while_running_keeps_partial(env):
    vpath = _make_video(env, 8)
    gate = threading.Event()
    entered = threading.Event()

    class _GatedFaces(_FakeFaces):
        def analyze(self, frame, embed=False):
            entered.set()
            gate.wait(timeout=5)
            return [], [_FakeFace()]

    tasks = TaskService(env)
    svc = IngestService(env, _GatedFaces(), _FakeIdentities(), tasks)
    s = dbsession.SessionLocal()
    try:
        tid = svc.import_video(s, vpath.read_bytes(), "t.avi", interval_s=0.5, max_frames=8)
    finally:
        s.close()
    assert entered.wait(timeout=5), "runner 未进入首帧分析"
    res = svc.request_cancel(tid)
    assert res["ok"] is True and res["status"] == "cancelling"
    gate.set()
    t = _wait_status(tid, ("cancelled",))
    assert t.result["cancelled"] is True
    assert len(t.result["sample_ids"]) == t.result["pending_faces"]
    tasks.shutdown()


def test_cancel_after_terminal_is_noop(env):
    tasks = TaskService(env)
    svc = IngestService(env, _FakeFaces(), _FakeIdentities(), tasks)
    s = dbsession.SessionLocal()
    try:
        t = tasks.create(s, "video_import", {"path": "x"})
        t.status = "done"
        s.commit()
        res = svc.request_cancel(t.id)
        assert res["ok"] is False and res["status"] == "done"
    finally:
        s.close()
        tasks.shutdown()
