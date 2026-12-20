"""Admin endpoints: audit query/export/groups, system info + integrity,
backup/restore, retention purge, cross-model reextract."""
from __future__ import annotations

import csv
import io
import re
import shutil
import time

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.api.deps import auth_guard, require_role
from app.core.config import APP_VERSION
from app.database import repository
from app.database.models import FaceEmbedding, FaceSample, Identity
from app.database.session import get_db
from app.services.backup_service import create_backup, list_backups, restore_backup

# auth_guard：/admin/* 一律 admin（路径级）；require_role("admin") 为显式第二道闸（批次 13）。
router = APIRouter(prefix="/api/v1/admin", tags=["admin"],
                   dependencies=[Depends(auth_guard), Depends(require_role("admin"))])


@router.get("/audit")
def audit_query(request: Request, db: Session = Depends(get_db),
                action: str | None = None, entity_type: str | None = None,
                entity_id: str | None = None, expr: str | None = None,
                sort_by: str = Query("ts", pattern="^(ts|actor|action|entity_type|entity_id)$"),
                order: str = Query("desc", pattern="^(asc|desc)$"),
                limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0)):
    try:
        rows, total = repository.query_audit(db, action, entity_type, entity_id, limit, offset,
                                             expr=expr, sort_by=sort_by, order=order)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"total": total, "items": [
        {"ts": r.ts.isoformat() if r.ts else None, "actor": r.actor, "action": r.action,
         "entity_type": r.entity_type, "entity_id": r.entity_id, "detail": r.detail} for r in rows]}


@router.get("/audit/export")
def audit_export(request: Request, db: Session = Depends(get_db),
                 expr: str | None = None, action: str | None = None,
                 entity_type: str | None = None, entity_id: str | None = None,
                 sort_by: str = Query("ts", pattern="^(ts|actor|action|entity_type|entity_id)$"),
                 order: str = Query("desc", pattern="^(asc|desc)$"),
                 limit: int = Query(50000, ge=1, le=200000)):
    """按当前表达式/排序导出全部匹配审计记录（CSV，含 UTF-8 BOM）。"""
    try:
        rows, _total = repository.query_audit(db, action, entity_type, entity_id,
                                              limit, 0, expr=expr, sort_by=sort_by, order=order)
    except ValueError as e:
        raise HTTPException(400, str(e))
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["ts", "actor", "action", "entity_type", "entity_id", "detail"])
    for r in rows:
        w.writerow([r.ts.isoformat() if r.ts else "", r.actor or "", r.action or "",
                    r.entity_type or "", r.entity_id or "", r.detail or ""])
    payload = "\ufeff" + buf.getvalue()          # BOM：Excel 直接打开不乱码
    stamp = time.strftime("%Y%m%d-%H%M%S")
    return Response(payload, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="audit-{stamp}.csv"'})


@router.get("/system")
def system_info(request: Request, db: Session = Depends(get_db)):
    cfg = request.app.state.cfg
    info = {"app_version": APP_VERSION,
            "uptime_s": round(time.time() - request.app.state.started_at, 1)}
    try:
        import psutil
        proc = psutil.Process()
        info.update({"cpu_percent": proc.cpu_percent(interval=0.1),
                     "mem_rss_mb": round(proc.memory_info().rss / 1e6, 1),
                     "sys_mem_percent": psutil.virtual_memory().percent})
        du = shutil.disk_usage(cfg.data_dir)
        info["disk_free_gb"] = round(du.free / 1e9, 2)
        info["disk_total_gb"] = round(du.total / 1e9, 2)
    except ImportError:
        info["psutil"] = "not installed (pip install psutil)"
    try:
        import torch
        if torch.cuda.is_available():
            free, total = torch.cuda.mem_get_info()
            info["gpu"] = {"name": torch.cuda.get_device_name(0),
                           "vram_free_gb": round(free / 2**30, 2),
                           "vram_total_gb": round(total / 2**30, 2)}
    except Exception:
        pass
    info["db_size_mb"] = round(cfg.db_path.stat().st_size / 1e6, 2) if cfg.db_path.exists() else 0
    info["counts"] = {
        "identities": db.scalar(select(func.count()).select_from(Identity)) or 0,
        "samples": db.scalar(select(func.count()).select_from(FaceSample)) or 0,
        "pending": db.scalar(select(func.count()).select_from(FaceSample)
                             .where(FaceSample.identity_id.is_(None))) or 0,
        "embeddings": db.scalar(select(func.count()).select_from(FaceEmbedding)) or 0,
    }
    # ---- 批次 10：文件完整性体检（原图 / 对齐图缺失计数） ----
    missing_original = missing_aligned = 0
    for rel_o, rel_a in db.execute(
            select(FaceSample.original_path, FaceSample.aligned_path)).all():
        if rel_o and not (cfg.data_dir / rel_o).exists():
            missing_original += 1
        if rel_a and not (cfg.data_dir / rel_a).exists():
            missing_aligned += 1
    info["integrity"] = {"missing_original": missing_original, "missing_aligned": missing_aligned}
    return info


class PurgeRequest(BaseModel):
    older_than_days: int | None = None


@router.post("/purge-pending")
def purge_pending(body: PurgeRequest, request: Request, db: Session = Depends(get_db)):
    days = (body.older_than_days if body.older_than_days is not None
            else request.app.state.cfg.ingest.pending_retention_days)
    n = request.app.state.identities.purge_pending(db, days)
    return {"purged": n, "older_than_days": days}


class BackupRequest(BaseModel):
    include_images: bool = True


@router.post("/backup")
def do_backup(body: BackupRequest, request: Request, db: Session = Depends(get_db)):
    try:
        path = create_backup(request.app.state.cfg, db, include_images=body.include_images)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"file": path.name, "size_mb": round(path.stat().st_size / 1e6, 2)}


@router.get("/backups")
def backups(request: Request):
    return list_backups(request.app.state.cfg)


@router.get("/backups/{name}")
def download_backup(request: Request, name: str):
    cfg = request.app.state.cfg
    if not re.fullmatch(r"[A-Za-z0-9._\-]+\.zip", name):
        raise HTTPException(400, "invalid backup name")
    p = cfg.backups_dir / name
    if not p.exists():
        raise HTTPException(404, "backup not found")
    return FileResponse(p, filename=name, media_type="application/zip")


class RestoreRequest(BaseModel):
    filename: str
    confirm: bool = False


@router.post("/restore")
def do_restore(body: RestoreRequest, request: Request):
    try:
        return restore_backup(request.app.state.cfg, body.filename, confirm=body.confirm,
                              indexes=request.app.state.indexes)
    except (ValueError, LookupError) as e:
        raise HTTPException(400, str(e))


# ==== 跨模型特征迁移（换嵌入模型不用重新录图）====
class ReextractIn(BaseModel):
    pipeline: str
    identity_ids: list[str] = []
    overwrite: bool = False
    limit: int = 500


@router.post("/reextract")
def reextract(request: Request, body: ReextractIn, db: Session = Depends(get_db)):
    try:
        res = request.app.state.cluster.reextract(
            db, body.pipeline, body.identity_ids, body.overwrite, body.limit)
    except (ValueError, LookupError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    repository.audit(db, "admin.reextract", "model", body.pipeline,
                     {"processed": res["processed"], "failed": len(res["failed"])})
    db.commit()
    return res


@router.get("/audit/groups")
def audit_groups(request: Request, db: Session = Depends(get_db),
                 group_by: str = Query("action", pattern="^(action|actor|entity_type|entity_id)$"),
                 expr: str | None = None, action: str | None = None,
                 entity_type: str | None = None, entity_id: str | None = None,
                 limit: int = Query(50, ge=1, le=200)):
    try:
        groups = repository.audit_group_counts(db, group_by, expr=expr, action=action,
                                               entity_type=entity_type, entity_id=entity_id,
                                               limit=limit)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"group_by": group_by, "groups": groups}


# ==== 批次 17：失效样本记录清理（体检 missing>0 时使用；预览/确认两段式）====
class PurgeIntegrityRequest(BaseModel):
    confirm: bool = False


@router.post("/integrity/purge")
def integrity_purge(request: Request, body: PurgeIntegrityRequest, db: Session = Depends(get_db)):
    """仅清理「原图与对齐图均已丢失」的失效样本记录（保留单缺对齐图的样本）。
    confirm=false 只预览；confirm=true 执行：删特征+样本记录并移除索引键。"""
    cfg = request.app.state.cfg
    rows = db.execute(select(FaceSample.id, FaceSample.original_path,
                             FaceSample.aligned_path)).all()
    dead = [sid for sid, rel_o, rel_a in rows
            if not (rel_o and (cfg.data_dir / rel_o).exists())
            and not (rel_a and (cfg.data_dir / rel_a).exists())]
    if not body.confirm:
        return {"confirm": False, "candidates": len(dead), "ids": dead[:50]}
    if not dead:
        return {"confirm": True, "purged": 0}
    erows = []
    for i in range(0, len(dead), 500):            # 分块，规避 SQLite 变量数上限
        chunk = dead[i:i + 500]
        erows += db.execute(select(FaceEmbedding.model_id, FaceEmbedding.index_key)
                            .where(FaceEmbedding.sample_id.in_(chunk))).all()
        db.execute(delete(FaceEmbedding).where(FaceEmbedding.sample_id.in_(chunk)))
        db.execute(delete(FaceSample).where(FaceSample.id.in_(chunk)))
    repository.audit(db, "admin.integrity_purge", "sample", dead[0], {"purged": len(dead)})
    db.commit()
    by_model: dict[str, list] = {}
    for mid, key in erows:
        if key is not None:
            by_model.setdefault(mid, []).append(key)
    for mid, keys in by_model.items():
        try:
            request.app.state.indexes.remove(mid, keys)
        except Exception:
            pass    # 索引清理失败不阻断；设置页「重建索引」可兜底
    return {"confirm": True, "purged": len(dead),
            "by_model": {k: len(v) for k, v in by_model.items()}}
