"""WebSocket task progress feed: /ws/tasks?token=..."""
from __future__ import annotations

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

from app.core.security import decode_token
from app.database import session as dbsession

router = APIRouter()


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
    try:
        while True:
            msg = await queue.get()
            await websocket.send_json(msg)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        svc.unsubscribe(queue)
