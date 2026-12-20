"""WebSocket task progress feed: /ws/tasks?token=..."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

from app.core.security import decode_token
from app.database import session as dbsession

router = APIRouter()

# 关闭哨兵：正常结束路径（非取消）可用；取消路径靠下面 except 兜底
_CLOSE = object()
_QUEUES: "set[asyncio.Queue]" = set()


def shutdown_ws() -> None:
    """在优雅窗口内被调用时能唤醒循环；若已被强制 cancel 则无害。"""
    for q in list(_QUEUES):
        try:
            q.put_nowait(_CLOSE)
        except Exception:
            pass


@router.websocket("/ws/tasks")
async def ws_tasks(websocket: WebSocket, token: str | None = Query(None)):
    svc = websocket.app.state.tasks
    us = websocket.app.state.user_service
    if us.cfg.security.auth_enabled:
        db = dbsession.SessionLocal()
        try:
            payload = decode_token(us.secret(db), token or "")
        finally:
            db.close()
        if payload is None:
            await websocket.close(code=4401)
            return

    await websocket.accept()
    queue = svc.subscribe()
    _QUEUES.add(queue)
    cancelled = False
    try:
        while True:
            try:
                msg = await asyncio.wait_for(queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                continue
            if msg is _CLOSE:
                break
            await websocket.send_json(msg)
    except WebSocketDisconnect:
        pass                       # 客户端主动断开：正常
    except RuntimeError:
        pass                       # 连接已关后再 send 的兜底：正常
    except asyncio.CancelledError:
        # 关键改动：不 re-raise。
        # 优雅关闭超时时 uvicorn 会 cancel 本协程；re-raise 会被记成
        # "Exception in ASGI application"（就是本轮刷屏的来源）。
        # 安静返回即可——cleanup 放到下面的 finally。
        cancelled = True
    finally:
        # 只做【同步】清理：一旦处于取消态，再 await 任何东西都会二次抛
        # CancelledError 并逃逸，所以这里绝不能写 await。
        _QUEUES.discard(queue)
        svc.unsubscribe(queue)

    if not cancelled:
        # 仅正常路径尝试优雅关连接；取消路径直接返回，不再 await。
        try:
            await websocket.close()
        except Exception:
            pass
