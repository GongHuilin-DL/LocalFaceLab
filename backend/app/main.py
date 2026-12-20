from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.api import admin, auth, ws
from app.api.deps import auth_guard
from app.api.v1 import router as v1_router
from app.core.config import APP_VERSION, AppConfig
from app.database.session import init_db
from app.models.registry import ModelRegistry
from app.search.index_manager import IndexManager
from app.search.search_engine import SearchEngine
from app.services.face_service import FaceService
from app.services.identity_service import IdentityService
from app.services.ingest_service import IngestService
from app.services.model_service import ModelService
from app.services.recognition_service import RecognitionService
from app.services.task_service import TaskService
from app.services.user_service import UserService


logger = logging.getLogger("facelab")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    cfg = AppConfig()
    cfg.ensure_dirs()
    init_db(cfg)
    registry = ModelRegistry(cfg)
    face = FaceService(cfg, registry)
    face.warmup()
    indexes = IndexManager(cfg)
    app.state.cfg = cfg
    app.state.started_at = time.time()
    app.state.registry = registry
    app.state.face = face
    app.state.indexes = indexes
    app.state.search = SearchEngine(cfg, indexes)
    app.state.identities = IdentityService(cfg, face, indexes)
    # v0.5 聚类服务
    from app.services.cluster_service import ClusterService
    app.state.cluster = ClusterService(cfg, face, app.state.identities, indexes)

    app.state.recognition = RecognitionService(cfg, face, app.state.search)
    app.state.models = ModelService(cfg, face, indexes)
    app.state.tasks = TaskService(cfg)
    app.state.ingest = IngestService(cfg, face, app.state.identities, app.state.tasks)
    app.state.user_service = UserService(cfg)

    # first-run admin bootstrap — must never take the whole service down,
    # but its failure means nobody can log in, so log it loudly.
    from app.database import session as dbsession
    try:
        with dbsession.SessionLocal() as db:
            boot = app.state.user_service.bootstrap(db)
            app.state.models.restore_active(db)
        if boot:
            logger.warning(
                "首次启动：已创建管理员账号 %s，一次性密码见 %s（登录后请立即修改密码并删除该文件）",
                boot["username"], boot["one_time_file"])
        else:
            # logger.info("auth bootstrap: users already exist, skip")
            logger.warning("auth bootstrap: 已存在用户，跳过创建；忘记密码可执行 scripts/manage_admin.py reset-password")
    except Exception:
        # logger.exception("admin bootstrap failed; login will be unavailable until this is fixed")
        logger.exception("admin bootstrap failed —— 修复: python scripts/manage_admin.py bootstrap")

    app.state.tasks.attach_loop(asyncio.get_running_loop())
    yield
    # ---- shutdown ----
    # 注意：这段在 uvicorn 强制 cancel 连接之后才执行（见根因 1）。
    # 留着做后台任务收尾仍有意义，但不要指望它去“唤醒 WS”——
    # WS 的取消刷屏已由 ws.py 的 except CancelledError 兜底解决。
    ws.shutdown_ws()          # 优雅窗口内能唤醒则唤醒；否则无害
    app.state.tasks.shutdown()       # 同步方法，不要 await（上一轮的 await 是笔误）

app = FastAPI(title="LocalFaceLab", version=APP_VERSION, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(v1_router, dependencies=[Depends(auth_guard)])
app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(ws.router)

# ---- 前端托管：有 frontend/dist 时单进程部署；没有时返回引导信息 ----
_FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if _FRONTEND_DIST.exists():
    app.mount("/", StaticFiles(directory=str(_FRONTEND_DIST), html=True), name="frontend")
else:

    @app.get("/", include_in_schema=False)
    def _root_hint():
        return {
            "app": "LocalFaceLab",
            "version": APP_VERSION,
            "hint": "开发模式：请访问前端 http://localhost:5173 （npm run dev）；本端口只提供 API。"
                    "单进程部署：cd frontend && npm run build 后重启后端。",
            "api_docs": "/docs",
            "health": "/api/v1/health",
        }

    @app.get("/favicon.ico", include_in_schema=False)
    def _favicon():
        return Response(status_code=204)

