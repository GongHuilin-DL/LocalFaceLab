"""Backup / restore / identity export-import (Phase 6-7)."""
from __future__ import annotations

import io
import json
import re
import shutil
import sqlite3
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np
from sqlalchemy import func, select

from app.core.config import APP_VERSION, AppConfig
from app.database import repository
from app.database import session as dbsession
from app.database.models import FaceEmbedding, FaceSample, Identity, TaskRecord
from app.vision.quality import QualityMetrics

MANIFEST = "manifest.json"
_NAME_RE = r"[A-Za-z0-9._\-]+\.zip"


def _counts_raw(db_path: Path) -> dict:
    con = sqlite3.connect(str(db_path))
    try:
        cur = con.cursor()
        out = {}
        for table in ("identities", "face_samples", "face_embeddings", "users"):
            try:
                out[table] = cur.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            except sqlite3.OperationalError:
                out[table] = 0
        return out
    finally:
        con.close()


def create_backup(cfg: AppConfig, db=None, include_images: bool = True, tag: str | None = None) -> Path:
    cfg.backups_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = cfg.backups_dir / f"{tag or 'backup'}_{ts}.zip"
    if db is not None:
        counts = {"identities": db.scalar(select(func.count()).select_from(Identity)) or 0,
                  "samples": db.scalar(select(func.count()).select_from(FaceSample)) or 0}
    else:
        counts = _counts_raw(cfg.db_path)
    # consistent snapshot even with WAL active
    tmp_db = cfg.backups_dir / f".{out.name}.db"
    src = sqlite3.connect(str(cfg.db_path))
    dst = sqlite3.connect(str(tmp_db))
    with dst:
        src.backup(dst)
    src.close()
    dst.close()
    try:
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(MANIFEST, json.dumps({
                "format": "facelab-backup", "version": 1,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "app_version": APP_VERSION, "include_images": include_images,
                "db_file": cfg.db_path.name, "counts": counts}, ensure_ascii=False, indent=2))
            z.write(tmp_db, arcname=f"database/{cfg.db_path.name}")
            for f in sorted(cfg.indexes_dir.glob("*.faiss")):
                z.write(f, arcname=f"indexes/{f.name}")
            if include_images:
                for f in sorted(cfg.samples_dir.rglob("*")):
                    if f.is_file():
                        z.write(f, arcname=f"samples/{f.relative_to(cfg.samples_dir).as_posix()}")
    finally:
        tmp_db.unlink(missing_ok=True)
    return out


def list_backups(cfg: AppConfig) -> list[dict]:
    cfg.backups_dir.mkdir(parents=True, exist_ok=True)
    items = []
    for p in sorted(cfg.backups_dir.glob("*.zip"), reverse=True):
        st = p.stat()
        items.append({"name": p.name, "size_mb": round(st.st_size / 1e6, 2),
                      "created_at": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")})
    return items


def restore_backup(cfg: AppConfig, filename: str, *, confirm: bool = False, indexes=None) -> dict:
    if not re.fullmatch(_NAME_RE, filename):
        raise ValueError("invalid backup filename")
    zpath = cfg.backups_dir / filename
    if not zpath.exists():
        raise LookupError(f"backup not found: {filename}")
    staging = cfg.data_dir / "_restore_staging"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    with zipfile.ZipFile(zpath) as z:
        names = z.namelist()
        meta = json.loads(z.read(MANIFEST).decode("utf-8"))
        if meta.get("format") != "facelab-backup":
            raise ValueError("not a facelab backup")
        z.extractall(staging)
    db_file = staging / "database" / meta["db_file"]
    if not db_file.exists():
        raise ValueError("backup missing database file")
    result = {"dry_run": not confirm, "manifest": meta,
              "counts_after_restore": _counts_raw(db_file), "files": len(names)}
    if not confirm:
        shutil.rmtree(staging, ignore_errors=True)
        return result
    # 有任务运行时拒绝恢复
    if cfg.db_path.exists() and dbsession.SessionLocal is not None:
        with dbsession.SessionLocal() as s:
            running = s.scalar(select(func.count()).select_from(TaskRecord)
                               .where(TaskRecord.status == "running")) or 0
        if running:
            raise ValueError(f"{running} task(s) still running; wait or restart before restore")
    # 1) 自动快照当前状态（可回退）
    pre = create_backup(cfg, include_images=True, tag="pre_restore") if cfg.db_path.exists() else None
    # 2) 关引擎，换文件
    if dbsession._engine is not None:
        dbsession._engine.dispose()
    trash = cfg.data_dir / f"_trash_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    trash.mkdir()
    for p in (cfg.db_path, Path(str(cfg.db_path) + "-wal"), Path(str(cfg.db_path) + "-shm")):
        if p.exists():
            shutil.move(str(p), trash / p.name)
    for d in (cfg.indexes_dir, cfg.samples_dir):
        if d.exists():
            shutil.move(str(d), trash / d.name)
    # 3) 放置恢复文件
    cfg.db_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(str(db_file), str(cfg.db_path))
    for src, dst in ((staging / "indexes", cfg.indexes_dir), (staging / "samples", cfg.samples_dir)):
        if src.exists():
            shutil.copytree(src, dst)
        else:
            dst.mkdir(parents=True, exist_ok=True)
    # 4) 重建引擎与索引缓存
    dbsession.init_db(cfg)
    if indexes is not None:
        indexes.reload()
    shutil.rmtree(staging, ignore_errors=True)
    result.update({"restored": True, "pre_restore_backup": pre.name if pre else None})
    return result


def export_identity(cfg: AppConfig, db, identity_service, identity_id: str,
                    include_embeddings: bool = False) -> Path:
    d = identity_service.identity_to_dict(db, identity_id)  # LookupError -> 404
    samples = identity_service.list_samples(db, identity_id=identity_id, limit=100000)
    cfg.exports_dir.mkdir(parents=True, exist_ok=True)
    out = cfg.exports_dir / f"identity_{identity_id}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"
    meta_samples = []
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for i, s in enumerate(samples):
            orig = cfg.data_dir / s.original_path
            aln = cfg.data_dir / s.aligned_path if s.aligned_path else None
            z.write(orig, f"images/{i:04d}.jpg")
            has_aligned = bool(aln and aln.exists())
            if has_aligned:
                z.write(aln, f"aligned/{i:04d}.jpg")
            emb_list = []
            if include_embeddings:
                for e in db.scalars(select(FaceEmbedding).where(FaceEmbedding.sample_id == s.id)).all():
                    vec = np.frombuffer(e.vector, dtype=np.float32)
                    emb_list.append({"model_id": e.model_id, "dim": int(e.dim),
                                     "vector": [round(float(x), 6) for x in vec]})
            meta_samples.append({"image": f"images/{i:04d}.jpg",
                                 "aligned": f"aligned/{i:04d}.jpg" if has_aligned else None,
                                 "source_type": s.source_type, "source_ref": s.source_ref,
                                 "det_score": s.det_score, "quality_score": s.quality_score,
                                 "quality_json": s.quality_json, "embeddings": emb_list})
        z.writestr("meta.json", json.dumps({
            "format": "facelab-identity-export", "version": 1,
            "identity": {"display_name": d["display_name"], "external_id": d["external_id"],
                         "notes": d["notes"]},
            "samples": meta_samples}, ensure_ascii=False, indent=2))
    return out


def import_identity(cfg: AppConfig, db, identity_service, face_service, data: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        meta = json.loads(z.read("meta.json").decode("utf-8"))
        if meta.get("format") != "facelab-identity-export":
            raise ValueError("not an identity export")
        ident = meta["identity"]
        identity = identity_service.create_identity(db, ident["display_name"],
                                                    ident.get("external_id"), ident.get("notes"))
        by_model: dict[str, list] = {}
        imported = skipped = 0
        for s in meta["samples"]:
            bgr = cv2.imdecode(np.frombuffer(z.read(s["image"]), np.uint8), cv2.IMREAD_COLOR)
            if bgr is None:
                skipped += 1
                continue
            aligned = None
            if s.get("aligned"):
                aligned = cv2.imdecode(np.frombuffer(z.read(s["aligned"]), np.uint8), cv2.IMREAD_COLOR)
            emb = model_id = None
            if aligned is not None:
                emb, model_id = face_service.extract_aligned_only(aligned)
            if emb is None:
                skipped += 1
                continue
            qj = json.loads(s.get("quality_json") or "{}")
            q = QualityMetrics(det_score=float(s.get("det_score") or 0.0), interocular_px=0.0,
                               sharpness=0.0, brightness=0.0, contrast=0.0, yaw_ratio=0.0,
                               roll_deg=0.0, pitch_ratio_dev=0.0,
                               score=float(s.get("quality_score") or 0.0),
                               warnings=list(qj.get("warnings", [])))
            sid, key, vec = identity_service._store_face(
                db, bgr, None, aligned, emb, model_id, q, identity.id,
                s.get("source_type") or "import", s.get("source_ref"), bgr.shape[1], bgr.shape[0])
            by_model.setdefault(model_id, []).append((key, vec))
            imported += 1
        repository.audit(db, "identity.import", "identity", identity.id, {"samples": imported})
        db.commit()
        for mid, items in by_model.items():
            identity_service.indexes.add(mid, np.asarray([k for k, _ in items], dtype="int64"),
                                         np.stack([v for _, v in items]))
    return {"identity_id": identity.id, "imported": imported, "skipped": skipped}
