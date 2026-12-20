from __future__ import annotations

import asyncio
import traceback
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import select

from app.core.config import AppConfig
from app.database import session as dbsession
from app.database.models import TaskRecord, gen_id


class TaskService:
    def __init__(self, cfg: AppConfig, max_workers: int = 2):
        self.cfg = cfg
        self.executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="facelab-task")
        self._loop: asyncio.AbstractEventLoop | None = None
        self._subscribers: set[asyncio.Queue] = set()

    # ---- WebSocket broadcast ----------------------------------------------
    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subscribers.discard(q)

    def _broadcast(self, task_id: str, status: str | None = None,
                   progress: float | None = None, message: str | None = None) -> None:
        if self._loop is None or not self._subscribers:
            return
        msg = {"task_id": task_id, "status": status, "progress": progress, "message": message}
        for q in list(self._subscribers):
            try:
                self._loop.call_soon_threadsafe(self._safe_put, q, msg)
            except RuntimeError:
                pass

    @staticmethod
    def _safe_put(q: asyncio.Queue, msg: dict) -> None:
        if not q.full():
            q.put_nowait(msg)

    # ---- task lifecycle -----------------------------------------------------
    def create(self, session, task_type: str, params: dict) -> TaskRecord:
        t = TaskRecord(id=gen_id(), type=task_type, params=params)
        session.add(t)
        session.commit()
        return t

    def submit(self, task_id: str, runner) -> str:
        def _wrap():
            db = dbsession.SessionLocal()
            try:
                t = db.get(TaskRecord, task_id)
                # ---- 批次 18 根因修复 ①：排队期间已被取消 → 不启动 runner ----
                # （原实现会把它覆写成 running 再靠 runner 自行收尾；现在直接终结并补齐对账 result）
                if t.status == "cancelled":
                    if not isinstance(t.result, dict) or not t.result.get("cancelled"):
                        t.result = {"cancelled": True, "frames_processed": 0, "pending_faces": 0,
                                    "rejected": 0, "duplicates": 0, "sample_ids": []}
                    db.commit()
                    return
                t.status = "running"
                db.commit()
                self._broadcast(task_id, status="running", progress=0.0)
                last = {"pct": -1}

                def progress(frac: float, message: str | None = None):
                    pct = int(max(0.0, min(1.0, float(frac))) * 100)
                    d2 = dbsession.SessionLocal()
                    try:
                        t2 = d2.get(TaskRecord, task_id)
                        if t2 is None:
                            return
                        t2.progress = pct / 100.0
                        if message:
                            t2.message = message
                        d2.commit()
                    finally:
                        d2.close()
                    if pct != last["pct"] or message:
                        last["pct"] = pct
                        self._broadcast(task_id, status="running", progress=pct / 100.0, message=message)

                result = runner(task_id, progress)
                d3 = dbsession.SessionLocal()
                try:
                    t3 = d3.get(TaskRecord, task_id)
                    # ---- 批次 18 根因修复 ②：协作式取消的终态不被覆写 ----
                    # runner 已通过 _finish_cancelled 写入 cancelled + result（含 sample_ids）。
                    # cancelling（取消请求落在收尾竞态窗口）视为取消迟到 → 按完成处理。
                    if t3.status == "cancelled":
                        pass
                    else:
                        t3.status = "done"
                        t3.progress = 1.0
                        t3.result = result
                    d3.commit()
                finally:
                    d3.close()
                self._broadcast(task_id, status="done", progress=1.0)
            except Exception as e:
                d4 = dbsession.SessionLocal()
                try:
                    t4 = d4.get(TaskRecord, task_id)
                    t4.status = "error"
                    t4.error = f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=5)}"
                    d4.commit()
                finally:
                    d4.close()
                self._broadcast(task_id, status="error", message=f"{type(e).__name__}: {e}")
            finally:
                db.close()
        self.executor.submit(_wrap)
        return task_id

    def list(self, session, limit: int = 50):
        return list(session.scalars(
            select(TaskRecord).order_by(TaskRecord.created_at.desc()).limit(limit)).all())

    def request_cancel_running(self) -> None:
        # 关闭前调用：把 running 任务置为 cancelling，触发 runner 的协作式取消收尾，
        # 避免工作线程在解释器退出的 atexit join 处卡住（根因 B）。
        db = dbsession.SessionLocal()
        try:
            for t in db.scalars(
                select(TaskRecord).where(TaskRecord.status == 'running')
            ).all():
                t.status = 'cancelling'
            db.commit()
        except Exception:
            db.rollback()
        finally:
            db.close()

    def shutdown(self) -> None:
        self.request_cancel_running()                              # 让在跑 runner 自行收尾
        self.executor.shutdown(wait=False, cancel_futures=True)    # 取消未开始的排队任务
