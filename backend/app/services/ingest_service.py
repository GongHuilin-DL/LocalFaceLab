"""Ingest: SSRF-guarded URL import and deduplicating video frame sampling.

取消契约（批次 8/18/23）：request_cancel 置 queued→cancelled / running→cancelling；
runner 每轮开头经 _cancel_requested（内存快路径 + DB 权威检查）感知；
终态与对账 result（含 sample_ids）由 _finish_cancelled / 正常返回两条路径写入，
task_service 不再覆写 cancelled（根因修复 ①②）。
"""
from __future__ import annotations

import urllib.request
from pathlib import Path

import cv2
import numpy as np

from app.core.config import AppConfig
from app.core.images import decode_image_bytes
from app.core.urlguard import assert_url_safe
from app.database import repository as repo
from app.database import session as dbsession
from app.database.models import TaskRecord, gen_id
from app.vision.dedup import is_duplicate
from app.vision.quality import assess_face
from sqlalchemy import select


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        assert_url_safe(newurl)  # 每一跳重定向都重新校验
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_url(url: str, *, max_bytes: int, timeout: float = 15.0) -> tuple[bytes, str]:
    req = urllib.request.Request(url, headers={"User-Agent": "LocalFaceLab/0.3"})
    opener = urllib.request.build_opener(_SafeRedirect)
    with opener.open(req, timeout=timeout) as r:
        ctype = r.headers.get("Content-Type", "")
        if int(r.headers.get("Content-Length") or 0) > max_bytes:
            raise ValueError(f"remote content too large: {r.headers.get('Content-Length')} bytes")
        buf = bytearray()
        while True:
            chunk = r.read(65536)
            if not chunk:
                break
            buf.extend(chunk)
            if len(buf) > max_bytes:
                raise ValueError("remote content too large")
    return bytes(buf), ctype


class IngestService:
    def __init__(self, cfg: AppConfig, face_service, identity_service, task_service):
        self.cfg = cfg
        self.faces = face_service
        self.identities = identity_service
        self.tasks = task_service
        self._cancel_ids: set[str] = set()   # 批次 23：本进程内取消快路径

    # ---- 图片 -------------------------------------------------------------
    def import_image_bytes(self, session, data: bytes, *, source_type="url", source_ref=None,
                           identity_id=None, face_policy="best"):
        img = decode_image_bytes(data, self.cfg.api.max_image_side)
        if identity_id:
            return self.identities.add_sample(session, identity_id, img,
                                              source_type=source_type, source_ref=source_ref,
                                              face_policy=face_policy)
        return self.identities.create_pending(session, img, source_type=source_type,
                                              source_ref=source_ref)

    def import_from_url(self, session, url: str, identity_id=None):
        assert_url_safe(url)
        data, _ = fetch_url(url, max_bytes=self.cfg.api.max_upload_mb * 1024 * 1024)
        decode_image_bytes(data, self.cfg.api.max_image_side)  # 先验证确为图片
        return self.import_image_bytes(session, data, source_type="url", source_ref=url,
                                       identity_id=identity_id)

    # ---- 视频 ---------------------------------------------------------------
    def import_video(self, session, data: bytes, filename: str, *, interval_s=1.0,
                     max_frames=100, max_faces_per_frame=3, start_s=0.0, end_s=0.0,
                     keep_video=False) -> str:
        self.cfg.videos_dir.mkdir(parents=True, exist_ok=True)
        suffix = Path(filename).suffix or ".mp4"
        vpath = self.cfg.videos_dir / f"{gen_id()}{suffix}"
        vpath.write_bytes(data)
        task = self.tasks.create(session, "video_import", {
            "path": str(vpath), "interval_s": float(interval_s), "max_frames": int(max_frames),
            "max_faces_per_frame": int(max_faces_per_frame), "start_s": float(start_s),
            "end_s": float(end_s), "keep_video": bool(keep_video)})
        self.tasks.submit(task.id, self._video_runner)
        return task.id

    def request_cancel(self, task_id: str) -> dict:
        """协作式取消入口（POST /tasks/{id}/cancel，批次 23 接线）：
        queued → 直接取消并补齐对账 result；running → cancelling，runner 下一抽中帧收尾。"""
        s = dbsession.SessionLocal()
        try:
            t = s.get(TaskRecord, task_id)
            if t is None:
                raise LookupError("task not found")
            if t.status in ("done", "error", "cancelled"):
                return {"ok": False, "status": t.status,
                        "message": f"任务已结束（{t.status}），无需取消"}
            prev = t.status
            t.status = "cancelled" if prev == "queued" else "cancelling"
            if t.status == "cancelled":
                t.result = {"cancelled": True, "frames_processed": 0, "pending_faces": 0,
                            "rejected": 0, "duplicates": 0, "sample_ids": []}
            repo.audit(s, "task.cancel", "task", task_id, {"from": prev})
            s.commit()
            if t.status == "cancelling":
                self._cancel_ids.add(task_id)
            return {"ok": True, "status": t.status,
                    "message": ("已取消（任务尚未开始）" if t.status == "cancelled"
                                else "已请求取消：将在下一抽中帧停止，已入库部分保留")}
        finally:
            s.close()

    def _cancel_requested(self, task_id: str) -> bool:
        """内存快路径（request_cancel 立即生效）+ DB 权威检查（跨会话可见）。"""
        if task_id in self._cancel_ids:
            return True
        s = dbsession.SessionLocal()
        try:
            return s.scalar(select(TaskRecord.status).where(TaskRecord.id == task_id)) \
                   in ("cancelling", "cancelled")
        finally:
            s.close()

    def _finish_cancelled(self, task_id, db, frames, created, rejected, duplicates, msg,
                          sample_ids):
        t = db.get(TaskRecord, task_id)
        t.status = "cancelled"
        t.message = msg
        t.result = {"cancelled": True, "frames_processed": frames, "pending_faces": created,
                    "rejected": rejected, "duplicates": duplicates,
                    "sample_ids": list(sample_ids)}
        db.commit()

    def _video_runner(self, task_id: str, progress):
        db = dbsession.SessionLocal()
        try:
            params = db.get(TaskRecord, task_id).params
        finally:
            db.close()
        path = Path(params["path"])
        interval = max(0.1, float(params.get("interval_s", 1.0)))
        max_frames = int(params.get("max_frames", 100))
        mpf = int(params.get("max_faces_per_frame", 3))
        start_s = float(params.get("start_s", 0.0))
        end_s = float(params.get("end_s", 0.0)) or None
        keep = bool(params.get("keep_video", False))
        cap = cv2.VideoCapture(str(path))
        if not cap.isOpened():
            raise ValueError(f"cannot open video: {path.name}")
        fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
        step = max(1, int(round(fps * interval)))
        qkw = self.identities.quality_kwargs
        dedup_on = self.cfg.ingest.dedup_enabled
        thr = self.cfg.ingest.dedup_threshold
        cap_faces = self.cfg.ingest.max_faces_per_video_task
        accepted: list[np.ndarray] = []
        created_ids: list[str] = []   # 批次 15/23：精确批次对账（前端只载入本批样本）
        created = rejected = duplicates = frames = 0
        idx = 0
        db = dbsession.SessionLocal()
        cancelled = False
        try:
            while frames < max_frames:
                if self._cancel_requested(task_id):
                    cancelled = True
                    break
                ok = cap.grab()
                if not ok:
                    break
                t_s = idx / fps
                idx += 1
                if t_s < start_s:
                    continue
                if end_s is not None and t_s > end_s:
                    break
                if (idx - 1) % step != 0:
                    continue
                ret, frame = cap.retrieve()
                if not ret:
                    continue
                _, faces = self.faces.analyze(frame, embed=False)
                for face in faces[:mpf]:
                    aligned, emb, mid = self.faces.embed_face(frame, face)
                    q = getattr(face, "quality", None) or assess_face(
                        aligned, face.landmarks5, face.det_score, **qkw)
                    if (q.det_score < self.cfg.quality.det_score_min
                            or q.score < self.cfg.search.min_quality_score):
                        rejected += 1
                        continue
                    if dedup_on and is_duplicate(emb, accepted, thr):
                        duplicates += 1
                        continue
                    row = self.identities.add_pending_face(db, frame, face, aligned, emb, mid, q,
                                                           source_type="video",
                                                           source_ref=f"{t_s:.2f}s")
                    sid = getattr(row, "id", None)
                    if sid is None and isinstance(row, dict):
                        sid = row.get("id") or row.get("sample_id")
                    if sid:
                        created_ids.append(str(sid))
                    accepted.append(emb)
                    created += 1
                    if created >= cap_faces:
                        break
                frames += 1
                progress(frames / max_frames, f"帧 {frames} · 待分配 {created} · 去重 {duplicates}")
                if created >= cap_faces:
                    break
            db.commit()
            if cancelled:
                self._finish_cancelled(task_id, db, frames, created, rejected, duplicates,
                                       f"已取消：处理 {frames} 帧，入库 {created} 张",
                                       created_ids)
        finally:
            cap.release()
            if not keep:
                path.unlink(missing_ok=True)
            db.close()
            self._cancel_ids.discard(task_id)
        if cancelled:
            return {"cancelled": True, "frames_processed": frames, "pending_faces": created,
                    "rejected": rejected, "duplicates": duplicates,
                    "sample_ids": list(created_ids)}
        return {"frames_processed": frames, "pending_faces": created,
                "rejected": rejected, "duplicates": duplicates,
                "sample_ids": list(created_ids)}
