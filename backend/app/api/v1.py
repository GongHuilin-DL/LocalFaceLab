"""REST API v1（Phase 2-5 原型 + v0.5 聚类 + Phase 6 导入导出 + 任务取消/终态自愈）。"""
from __future__ import annotations

import uuid as _uuid
from contextlib import contextmanager
from dataclasses import asdict

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import AppConfig
from app.core.images import decode_image_bytes
from app.database import repository as repo
from app.database.models import FaceSample, TaskRecord
from app.database.session import get_db
from app.schemas import (DetectResponse, EmbedResponse, FaceOut, IdentityOut, ModelInfoOut,
                         QualityOut, SampleOut, TaskOut, VerifyResponse)
from app.api.deps import auth_guard, require_role
from app.services import backup_service


router = APIRouter(prefix="/api/v1", tags=["facelab"], dependencies=[Depends(auth_guard)])


# ---------- helpers ----------
def _cfg(request: Request) -> AppConfig: return request.app.state.cfg
def _face(request): return request.app.state.face
def _ident(request): return request.app.state.identities
def _recog(request): return request.app.state.recognition
def _models(request): return request.app.state.models
def _tasks(request): return request.app.state.tasks
def _ingest(request): return request.app.state.ingest
def _indexes(request): return request.app.state.indexes
def _rid(): return _uuid.uuid4().hex[:12]


@contextmanager
def errors():
    try:
        yield
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


def _face_out(i, af) -> FaceOut:
    q = af.quality
    return FaceOut(face_id=f"face_{i:03d}", bbox=[float(x) for x in af.face.bbox],
                   landmarks5=[[float(a), float(b)] for a, b in af.face.landmarks5],
                   quality=QualityOut(det_score=q.det_score, interocular_px=q.interocular_px,
                                      sharpness=q.sharpness, brightness=q.brightness,
                                      contrast=q.contrast, yaw_ratio=q.yaw_ratio,
                                      roll_deg=q.roll_deg, score=q.score,
                                      warnings=list(q.warnings)))


def _sample_out(s: FaceSample) -> SampleOut:
    return SampleOut(id=s.id, identity_id=s.identity_id, source_type=s.source_type,
                     source_ref=s.source_ref, det_score=s.det_score,
                     quality_score=s.quality_score, width=s.width, height=s.height,
                     created_at=s.created_at.isoformat() if s.created_at else None,
                     image_url=f"/api/v1/samples/{s.id}/image",
                     aligned_url=f"/api/v1/samples/{s.id}/aligned")


def _task_out(t: TaskRecord) -> TaskOut:
    return TaskOut(id=t.id, type=t.type, status=t.status, progress=t.progress,
                   message=t.message, result=t.result,
                   created_at=t.created_at.isoformat() if t.created_at else None)


def _heal_task_state(t: TaskRecord) -> TaskRecord:
    """读取侧终态自愈（批次 11/18 双保险）：task_service 旧版会把协作式取消覆写成
    done + result.cancelled —— 读取时把可见状态纠正为 cancelled（只改内存不写库）。
    task_service 根因修复后新任务不再产生此类行，本函数保留用于兜底历史数据。"""
    try:
        r = t.result
        if isinstance(r, str):
            import json as _json
            r = _json.loads(r)
        if t.status == "done" and isinstance(r, dict) and r.get("cancelled"):
            t.status = "cancelled"
    except Exception:
        pass
    return t


# ---------- system ----------
@router.get("/health")
def health(request: Request, db: Session = Depends(get_db)):
    face = _face(request)
    per = {m: {"embeddings": repo.count_embeddings(db, m), "index": _indexes(request).count(m)}
           for m in repo.model_ids(db)}
    return {"status": "ok" if face.ready else "degraded", "model": face.active_name,
            "models_indexed": per}


@router.get("/config")
def get_config(request: Request):
    cfg = _cfg(request)
    return {"search": asdict(cfg.search), "quality": asdict(cfg.quality),
            "verify_threshold": cfg.api.verify_threshold,
            "limits": {"max_upload_mb": cfg.api.max_upload_mb,
                       "max_video_mb": cfg.api.max_video_mb,
                       "max_image_side": cfg.api.max_image_side}}


# ---------- inference ----------
@router.post("/detect", response_model=DetectResponse)
async def detect(request: Request, image: UploadFile = File(...)):
    cfg = _cfg(request)
    img = decode_image_bytes(await image.read(), cfg.api.max_image_side)
    analyzed = _face(request).detect(img)
    h, w = img.shape[:2]
    return DetectResponse(request_id=_rid(), width=w, height=h,
                          model_id=_face(request).active_name,
                          faces=[_face_out(i, af) for i, af in enumerate(analyzed)])


@router.post("/verify", response_model=VerifyResponse)
async def verify(request: Request, image_a: UploadFile = File(...), image_b: UploadFile = File(...),
                 threshold: float | None = Query(None, ge=-1.0, le=1.0)):
    cfg = _cfg(request)
    a = decode_image_bytes(await image_a.read(), cfg.api.max_image_side)
    b = decode_image_bytes(await image_b.read(), cfg.api.max_image_side)
    out = _face(request).verify(a, b, threshold)
    return VerifyResponse(request_id=_rid(), **out)


@router.post("/embeddings", response_model=EmbedResponse)
async def embeddings(request: Request, image: UploadFile = File(...),
                     face_index: int = Query(0, ge=0)):
    cfg = _cfg(request)
    img = decode_image_bytes(await image.read(), cfg.api.max_image_side)
    out = _face(request).embed_preview(img, face_index)
    if "error" in out:
        raise HTTPException(422, out["error"])
    return EmbedResponse(request_id=_rid(), model_id=out["model_id"],
                         embedding_dim=out["dim"], embedding_preview=out["preview"],
                         quality=QualityOut(**out["quality"]))


@router.post("/recognize")
async def recognize(request: Request, db: Session = Depends(get_db),
                    image: UploadFile = File(...),
                    face_index: int | None = Form(None), top_k: int | None = Form(None, ge=1, le=50)):
    cfg = _cfg(request)
    img = decode_image_bytes(await image.read(), cfg.api.max_image_side)
    with errors():
        out = _recog(request).recognize(db, img, face_index=face_index, top_k=top_k)
    out["request_id"] = _rid()
    return out


# ---------- models ----------
@router.get("/models", response_model=list[ModelInfoOut])
def list_models(request: Request, db: Session = Depends(get_db)):
    return _models(request).list_models(db)


class ActiveModelRequest(BaseModel):
    pipeline: str


@router.post("/models/active", response_model=ModelInfoOut)
def set_active_model(request: Request, body: ActiveModelRequest, db: Session = Depends(get_db)):
    svc = _models(request)
    with errors():
        svc.set_active(db, body.pipeline)
    return svc.info(db, body.pipeline)


# ---------- identities ----------
class IdentityCreate(BaseModel):
    display_name: str
    external_id: str | None = None
    notes: str | None = None


class IdentityUpdate(BaseModel):
    display_name: str | None = None
    external_id: str | None = None
    notes: str | None = None
    status: str | None = None


@router.get("/identities", response_model=list[IdentityOut])
def list_identities(request: Request, db: Session = Depends(get_db),
                    q: str | None = None, limit: int = Query(100, le=500), offset: int = 0):
    return _ident(request).list_identities(db, q=q, limit=limit, offset=offset)


@router.post("/identities", response_model=IdentityOut)
def create_identity(request: Request, body: IdentityCreate, db: Session = Depends(get_db)):
    svc = _ident(request)
    with errors():
        created = svc.create_identity(db, body.display_name, body.external_id, body.notes)
    return created


@router.get("/identities/page")
def list_identities_page(request: Request, db: Session = Depends(get_db),
                         q: str | None = None,
                         page: int = Query(1, ge=1),
                         page_size: int = Query(20, ge=1, le=100),
                         sort_by: str = Query("created_at", pattern="^(name|created_at|samples)$"),
                         order: str = Query("desc", pattern="^(asc|desc)$"),
                         preview_limit: int = Query(8, ge=0, le=50)):
    """服务端分页 + 全局排序 + 每身份预览样本 id（逻辑批次 10 起下沉 repository）。"""
    return repo.query_identities_page(db, q=q, page=page, page_size=page_size,
                                      sort_by=sort_by, order=order,
                                      preview_limit=preview_limit)


@router.get("/identities/{identity_id}")
def get_identity(request: Request, identity_id: str, db: Session = Depends(get_db)):
    svc = _ident(request)
    with errors():
        info = svc.identity_to_dict(db, identity_id)
        samples = svc.list_samples(db, identity_id=identity_id, limit=500)
    return {"identity": info, "samples": [_sample_out(s) for s in samples]}


@router.put("/identities/{identity_id}", response_model=IdentityOut)
def update_identity(identity_id: str, body: IdentityUpdate, request: Request,
                    db: Session = Depends(get_db)):
    with errors():
        _ident(request).update_identity(db, identity_id, **body.model_dump(exclude_none=True))
    return _ident(request).identity_to_dict(db, identity_id)


@router.delete("/identities/{identity_id}")
def delete_identity(request: Request, identity_id: str, db: Session = Depends(get_db)):
    with errors():
        _ident(request).delete_identity(db, identity_id)
    return {"ok": True}


class SourceBody(BaseModel):
    source_id: str


@router.post("/identities/{identity_id}/merge")
def merge_identity(request: Request, identity_id: str, body: SourceBody,
                   db: Session = Depends(get_db)):
    with errors():
        return _ident(request).merge_identities(db, identity_id, body.source_id)


@router.post("/identities/{identity_id}/verify")
async def verify_identity(request: Request, identity_id: str, db: Session = Depends(get_db),
                          image: UploadFile = File(...)):
    cfg = _cfg(request)
    img = decode_image_bytes(await image.read(), cfg.api.max_image_side)
    with errors():
        out = _recog(request).verify_identity(db, identity_id, img)
    out["request_id"] = _rid()
    return out


# ---------- samples ----------
@router.post("/identities/{identity_id}/samples")
async def add_sample(request: Request, identity_id: str, db: Session = Depends(get_db),
                     image: UploadFile = File(...),
                     face_policy: str = Form("best"),
                     face_index: int | None = Form(None)):
    if face_policy not in ("best", "all", "index"):
        raise HTTPException(400, "face_policy must be best|all|index")
    cfg = _cfg(request)
    img = decode_image_bytes(await image.read(), cfg.api.max_image_side)
    with errors():
        res = _ident(request).add_sample(db, identity_id, img, source_type="upload",
                                         face_policy=face_policy, face_index=face_index)
    res["request_id"] = _rid()
    return res


@router.post("/identities/{identity_id}/samples/batch")
async def add_samples_batch(request: Request, identity_id: str, db: Session = Depends(get_db),
                            files: list[UploadFile] = File(...)):
    cfg = _cfg(request)
    results = []
    for f in files:
        try:
            img = decode_image_bytes(await f.read(), cfg.api.max_image_side)
            res = _ident(request).add_sample(db, identity_id, img, source_type="upload")
            results.append({"file": f.filename, "enrolled": len(res.get("enrolled", [])),
                            "rejected": len(res.get("rejected", []))})
        except HTTPException:
            raise
        except Exception as e:
            results.append({"file": f.filename, "error": str(e)})
    return {"request_id": _rid(), "results": results}


@router.get("/samples", response_model=list[SampleOut])
def list_samples(request: Request, db: Session = Depends(get_db),
                 identity_id: str | None = None, pending: bool = False,
                 limit: int = Query(200, le=1000), offset: int = 0):
    rows = _ident(request).list_samples(db, identity_id=identity_id,
                                        pending=pending, limit=limit, offset=offset)
    return [_sample_out(s) for s in rows]


class SampleAssign(BaseModel):
    identity_id: str


@router.post("/samples/{sample_id}/assign", response_model=SampleOut)
def assign_sample(request: Request, sample_id: str, body: SampleAssign,
                  db: Session = Depends(get_db)):
    with errors():
        s = _ident(request).assign_sample(db, sample_id, body.identity_id)
    return _sample_out(s)


@router.delete("/samples/{sample_id}")
def delete_sample(request: Request, sample_id: str, db: Session = Depends(get_db)):
    with errors():
        _ident(request).delete_sample(db, sample_id)
    return {"ok": True}


@router.get("/samples/{sample_id}/image")
def sample_image(request: Request, sample_id: str, db: Session = Depends(get_db)):
    return _serve(request, db, sample_id, aligned=False)


@router.get("/samples/{sample_id}/aligned")
def sample_aligned(request: Request, sample_id: str, db: Session = Depends(get_db)):
    return _serve(request, db, sample_id, aligned=True)


def _serve(request: Request, db: Session, sample_id: str, aligned: bool) -> FileResponse:
    s = db.get(FaceSample, sample_id)
    if s is None:
        raise HTTPException(404, "sample not found")
    rel = (s.aligned_path if aligned and s.aligned_path else s.original_path)
    cfg = _cfg(request)
    root = cfg.data_dir.resolve()
    p = (cfg.data_dir / rel).resolve()
    # 字符串前缀判断会把 ".../data-evil/x" 误判为 ".../data" 之内的文件；
    # 用路径级相对性判断，杜绝 sibling 目录穿越。
    if not p.is_relative_to(root) or not p.exists():
        raise HTTPException(404, "file missing")
    return FileResponse(p)


# ---------- ingestion ----------
class ImportUrlRequest(BaseModel):
    url: str
    identity_id: str | None = None


@router.post("/import/url")
def import_url(request: Request, body: ImportUrlRequest, db: Session = Depends(get_db)):
    with errors():
        res = _ingest(request).import_from_url(db, body.url, identity_id=body.identity_id)
    res["request_id"] = _rid()
    return res


@router.post("/import/video")
async def import_video(request: Request, db: Session = Depends(get_db),
                       video: UploadFile = File(...),
                       interval_s: float = Form(1.0), max_frames: int = Form(100),
                       max_faces_per_frame: int = Form(3),
                       start_s: float = Form(0.0), end_s: float = Form(0.0),
                       keep_video: bool = Form(False)):
    cfg = _cfg(request)
    if interval_s <= 0:
        raise HTTPException(400, "interval_s must be > 0")
    data = await video.read()
    if len(data) > cfg.api.max_video_mb * 1024 * 1024:
        raise HTTPException(413, "video too large")
    with errors():
        task_id = _ingest(request).import_video(
            db, data, video.filename or "video.mp4", interval_s=interval_s,
            max_frames=max_frames, max_faces_per_frame=max_faces_per_frame,
            start_s=start_s, end_s=end_s, keep_video=keep_video)
    return {"request_id": _rid(), "task_id": task_id}


# ---------- tasks ----------
@router.get("/tasks", response_model=list[TaskOut])
def list_tasks(request: Request, db: Session = Depends(get_db), limit: int = Query(50, le=200)):
    return [_task_out(_heal_task_state(t)) for t in _tasks(request).list(db, limit)]


@router.get("/tasks/{task_id}", response_model=TaskOut)
def get_task(request: Request, task_id: str, db: Session = Depends(get_db)):
    t = db.get(TaskRecord, task_id)
    if t is None:
        raise HTTPException(404, "task not found")
    return _task_out(_heal_task_state(t))


@router.post("/tasks/{task_id}/cancel")
def cancel_task(request: Request, task_id: str, db: Session = Depends(get_db)):
    """协作式取消：queued → 立即取消；running → 下一抽中帧停止，已入库部分保留。"""
    with errors():
        return _ingest(request).request_cancel(task_id)


# ---------- admin ----------
@router.get("/admin/index-status")
def index_status(request: Request, db: Session = Depends(get_db)):
    out = []
    for m in repo.model_ids(db):
        emb, ic = repo.count_embeddings(db, m), _indexes(request).count(m)
        out.append({"model_id": m, "embeddings": emb, "index_count": ic,
                    "consistent": emb == ic})
    return out


class ReindexRequest(BaseModel):
    model_id: str


@router.post("/admin/reindex")
def reindex(request: Request, body: ReindexRequest, db: Session = Depends(get_db)):
    with errors():
        return _ident(request).rebuild_index(db, body.model_id)


# ---- Phase 6: identity export / import ------------------------------------
@router.get("/identities/{identity_id}/export", dependencies=[Depends(require_role("operator"))])
def export_identity(identity_id: str, request: Request, db: Session = Depends(get_db),
                    include_embeddings: bool = Query(False)):
    path = backup_service.export_identity(_cfg(request), db, _ident(request), identity_id,
                                          include_embeddings)
    return FileResponse(path, filename=path.name, media_type="application/zip")


@router.post("/identities/import", dependencies=[Depends(require_role("operator"))])
async def import_identity(request: Request, db: Session = Depends(get_db),
                          file: UploadFile = File(...)):
    data = await file.read()
    res = backup_service.import_identity(_cfg(request), db, _ident(request), _face(request), data)
    return {"request_id": _rid(), **res}


# ======================================================================
# v0.5 聚类：视频批次聚类 / 全库聚类核查（只产出建议；commit 才改库）
# ======================================================================

class ClusterParamsIn(BaseModel):
    similarity_threshold: float = 0.55
    min_cluster_size: int = 2
    video_id: str | None = None
    sample_ids: list[str] = []
    model_id: str | None = None


class GlobalClusterParamsIn(BaseModel):
    similarity_threshold: float = 0.55
    min_cluster_size: int = 2
    identity_ids: list[str] = []
    model_id: str | None = None


class VideoCommitIn(BaseModel):
    groups: list[dict] = []


class GlobalCommitIn(BaseModel):
    actions: list[dict] = []


@router.post("/cluster/video")
def cluster_video(request: Request, body: ClusterParamsIn, db: Session = Depends(get_db)):
    try:
        return request.app.state.cluster.cluster_video(
            db, body.video_id, body.sample_ids,
            body.similarity_threshold, body.min_cluster_size, body.model_id)
    except (ValueError, LookupError) as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/cluster/video/commit")
def cluster_video_commit(request: Request, body: VideoCommitIn,
                         db: Session = Depends(get_db)):
    return {"results": request.app.state.cluster.commit_video(db, body.groups)}


@router.post("/cluster/global")
def cluster_global(request: Request, body: GlobalClusterParamsIn,
                   db: Session = Depends(get_db)):
    try:
        return request.app.state.cluster.cluster_global(
            db, body.similarity_threshold, body.min_cluster_size,
            body.identity_ids, body.model_id)
    except (ValueError, LookupError) as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/cluster/global/commit")
def cluster_global_commit(request: Request, body: GlobalCommitIn,
                          db: Session = Depends(get_db)):
    return {"results": request.app.state.cluster.commit_global(db, body.actions)}
