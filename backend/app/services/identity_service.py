"""Identity / sample / embedding lifecycle with cascade delete, audit trail and index consistency."""
from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

import cv2
import numpy as np
from sqlalchemy import func, select, update

from app.core.config import AppConfig
from app.database import repository
from app.database.models import FaceSample, Identity, gen_id
from app.vision.quality import assess_face
from datetime import datetime, timedelta, timezone


def _imwrite(path: Path, img) -> None:
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 95])
    if not ok:
        raise ValueError("image encode failed")
    buf.tofile(str(path))  # unicode-safe on Windows


class IdentityService:
    def __init__(self, cfg: AppConfig, face_service, index_manager):
        self.cfg = cfg
        self.faces = face_service
        self.indexes = index_manager
        self._qkw = asdict(cfg.quality)

    # ---------- identities ----------
    def create_identity(self, session, display_name: str, external_id: str | None = None,
                        notes: str | None = None) -> Identity:
        if not display_name or not display_name.strip():
            raise ValueError("display_name is required")
        if external_id:
            dup = session.scalar(select(Identity).where(Identity.external_id == external_id))
            if dup:
                raise ValueError(f"external_id already exists: {external_id}")
        ident = Identity(id=gen_id(), display_name=display_name.strip(),
                         external_id=external_id, notes=notes)
        session.add(ident)
        session.flush()
        repository.audit(session, "identity.create", entity_type="identity", entity_id=ident.id,
                         detail={"display_name": display_name})
        session.commit()
        return ident

    def get_identity(self, session, identity_id: str) -> Identity:
        ident = session.get(Identity, identity_id)
        if ident is None:
            raise LookupError(f"identity not found: {identity_id}")
        return ident

    def identity_to_dict(self, session, identity_id: str) -> dict:
        ident = self.get_identity(session, identity_id)
        cnt = session.scalar(select(func.count()).select_from(FaceSample)
                             .where(FaceSample.identity_id == identity_id)) or 0
        return {"id": ident.id, "display_name": ident.display_name, "external_id": ident.external_id,
                "status": ident.status, "notes": ident.notes,
                "created_at": ident.created_at.isoformat() if ident.created_at else None,
                "sample_count": int(cnt)}

    def list_identities(self, session, q: str | None = None, limit: int = 100, offset: int = 0):
        stmt = select(Identity)
        if q:
            stmt = stmt.where(Identity.display_name.ilike(f"%{q}%") | Identity.external_id.ilike(f"%{q}%"))
        rows = session.scalars(stmt.order_by(Identity.created_at.desc()).offset(offset).limit(limit)).all()
        counts = dict(session.execute(
            select(FaceSample.identity_id, func.count())
            .where(FaceSample.identity_id.isnot(None))
            .group_by(FaceSample.identity_id)).all())
        items = [{"id": r.id, "display_name": r.display_name, "external_id": r.external_id,
                  "status": r.status, "notes": r.notes,
                  "created_at": r.created_at.isoformat() if r.created_at else None,
                  "sample_count": int(counts.get(r.id, 0))} for r in rows]
        return items

    def update_identity(self, session, identity_id: str, **fields) -> None:
        ident = self.get_identity(session, identity_id)
        new_ext = fields.get("external_id")
        if new_ext and new_ext != ident.external_id:
            dup = session.scalar(select(Identity).where(Identity.external_id == new_ext))
            if dup:
                raise ValueError("external_id already exists")
        for k in ("display_name", "external_id", "notes", "status"):
            if fields.get(k) is not None:
                setattr(ident, k, fields[k])
        repository.audit(session, "identity.update", entity_type="identity", entity_id=identity_id)
        session.commit()

    def delete_identity(self, session, identity_id: str) -> None:
        ident = self.get_identity(session, identity_id)
        samples = session.scalars(select(FaceSample)
                                  .where(FaceSample.identity_id == identity_id)).all()
        touched: set[str] = set()
        for s in samples:
            for e in list(s.embeddings):
                if e.index_key is not None:
                    touched.add(e.model_id)
                    self.indexes.remove(e.model_id, [e.index_key])
            self._unlink_sample_files(s)
            session.delete(s) 
        repository.audit(session, "identity.delete", entity_type="identity", entity_id=identity_id,
                         detail={"samples": len(samples)})
        session.delete(ident)  # FK ON DELETE CASCADE clears remaining rows
        session.commit()
        for m in touched:
            self.indexes.save(m)

    # def merge_identities(self, session, dst_id: str, src_id: str) -> dict:
    #     if dst_id == src_id:
    #         raise ValueError("cannot merge an identity into itself")
    #     self.get_identity(session, dst_id)
    #     self.get_identity(session, src_id)
    #     n = session.execute(update(FaceSample).where(FaceSample.identity_id == src_id)
    #                         .values(identity_id=dst_id)).rowcount
    #     repository.audit(session, "identity.merge", entity_type="identity", entity_id=dst_id,
    #                      detail={"source_id": src_id, "moved_samples": int(n)})
    #     session.expire(src)   # 丢弃可能已加载的 samples 集合状态
    #     session.delete(session.get(Identity, src_id))
    #     session.commit()
    #     return {"moved_samples": int(n)}


    def merge_identities(self, session, dst_id, src_id):
        """把 src 的全部样本迁移到 dst，然后删除 src 身份。

        顺序要点：先迁移 → expire(src) 丢弃集合状态 → 再 delete。
        """
        if dst_id == src_id:
            raise ValueError("cannot merge an identity into itself")
        self.get_identity(session, dst_id)          # 校验目标存在（不存在会 raise LookupError）
        src = self.get_identity(session, src_id)    # ← src 在这里才有定义
        n = session.execute(
            update(FaceSample)
            .where(FaceSample.identity_id == src_id)
            .values(identity_id=dst_id)
        ).rowcount
        repository.audit(session, "identity.merge",
                         entity_type="identity", entity_id=dst_id,
                         detail={"source_id": src_id, "moved_samples": int(n)})
        session.expire(src)   # 丢弃可能已加载的 samples 集合状态，防止 delete-orphan 误删刚迁移走的样本
        session.delete(src)   # 样本已全部迁走，DB 级联无残余
        session.commit()
        return {"moved_samples": int(n)}


    # ---------- samples ----------
    def add_sample(self, session, identity_id: str, image_bgr, *, source_type: str = "upload",
                   source_ref: str | None = None, face_policy: str = "best",
                   face_index: int | None = None, max_faces: int = 10) -> dict:
        self.get_identity(session, identity_id)
        model_id, faces = self.faces.analyze(image_bgr, embed=False)
        return self._process_faces(session, image_bgr, faces, model_id, identity_id=identity_id,
                                   source_type=source_type, source_ref=source_ref,
                                   policy=face_policy, face_index=face_index, max_faces=max_faces)

    def create_pending(self, session, image_bgr, *, source_type: str = "video",
                       source_ref: str | None = None, max_faces: int = 5) -> dict:
        """Collect faces into the unassigned pool (identity_id = NULL)."""
        model_id, faces = self.faces.analyze(image_bgr, embed=False)
        return self._process_faces(session, image_bgr, faces, model_id, identity_id=None,
                                   source_type=source_type, source_ref=source_ref,
                                   policy="all", max_faces=max_faces)

    def _process_faces(self, session, image_bgr, faces, model_id: str, *, identity_id,
                       source_type, source_ref, policy, face_index=None, max_faces=10) -> dict:
        h, w = image_bgr.shape[:2]
        if not faces:
            return {"model_id": model_id, "faces_detected": 0, "enrolled": [], "rejected": [],
                    "message": "no_face"}
        if policy == "index":
            if face_index is None or not (0 <= face_index < len(faces)):
                raise ValueError(f"face_index out of range (0..{len(faces) - 1})")
            chosen = [faces[face_index]]
        elif policy == "all":
            chosen = faces[:max_faces]
        else:
            chosen = [faces[0]]
        enrolled, rejected, keys, vecs = [], [], [], []
        for i, face in enumerate(chosen):
            aligned, emb, mid = self.faces.embed_face(image_bgr, face)
            # 质量分在 analyze() 阶段已算过（pipeline.analyze 对每张脸都先算 quality），
            # 这里直接复用；仅当传入的是裸 DetectedFace 时才重新计算。
            # 注意：不能对 embed 后的图重新算分——单色/全零图 sharpness=0 会被误判为低质量。
            q = getattr(face, "quality", None) or assess_face(
                aligned, face.landmarks5, face.det_score, **self._qkw)
            # q = assess_face(aligned, face.landmarks5, face.det_score, **self._qkw)
            reasons = []
            if q.det_score < self.cfg.quality.det_score_min:
                reasons.append("low_det_score")
            if q.score < self.cfg.search.min_quality_score:
                reasons.append("low_quality")
            if reasons:  # keep diagnostics visible in UI (doc §13.4)
                rejected.append({"face_index": i, "det_score": round(q.det_score, 3),
                                 "quality_score": round(q.score, 3), "reasons": reasons})
                continue
            sid, key, vec = self._store_face(session, image_bgr, face, aligned, emb, mid, q,
                                             identity_id, source_type, source_ref, w, h)
            enrolled.append({"sample_id": sid, "det_score": round(q.det_score, 3),
                             "quality_score": round(q.score, 3)})
            keys.append(key)
            vecs.append(vec)
        repository.audit(session, "sample.enroll", entity_type="identity", entity_id=identity_id,
                         detail={"enrolled": len(enrolled), "rejected": len(rejected),
                                 "source_type": source_type, "policy": policy})
        session.commit()
        if keys:  # index updated after DB commit; orphan keys are filtered at query time
            self.indexes.add(model_id, np.asarray(keys, dtype="int64"), np.stack(vecs))
        return {"model_id": model_id, "faces_detected": len(faces),
                "enrolled": enrolled, "rejected": rejected}

    def _store_face(self, session, image_bgr, face, aligned, emb, model_id, q,
                    identity_id, source_type, source_ref, w, h):
        sid = gen_id()
        folder = (self.cfg.samples_dir / identity_id) if identity_id else self.cfg.pending_dir
        folder.mkdir(parents=True, exist_ok=True)
        orig, aln = folder / f"{sid}.jpg", folder / f"{sid}.aligned.jpg"
        _imwrite(orig, image_bgr)
        _imwrite(aln, aligned)
        sample = FaceSample(
            id=sid, identity_id=identity_id,
            original_path=orig.relative_to(self.cfg.data_dir).as_posix(),
            aligned_path=aln.relative_to(self.cfg.data_dir).as_posix(),
            source_type=source_type, source_ref=source_ref, width=w, height=h,
            det_score=float(q.det_score), quality_score=float(q.score),
            quality_json=json.dumps({"warnings": q.warnings, "yaw_ratio": q.yaw_ratio,
                                     "sharpness": q.sharpness}, ensure_ascii=False))
        session.add(sample)
        session.flush()
        key = repository.next_index_key(session)
        session.add(type(sample).metadata.tables and None) if False else None  # no-op guard
        from app.database.models import FaceEmbedding
        session.add(FaceEmbedding(id=gen_id(), sample_id=sid, model_id=model_id,
                                  dim=int(emb.shape[0]),
                                  vector=emb.astype(np.float32).tobytes(), index_key=key))
        repository.audit(session, "sample.create", entity_type="sample", entity_id=sid,
                         detail={"identity_id": identity_id, "model_id": model_id})
        return sid, key, emb.astype(np.float32)

    def list_samples(self, session, identity_id: str | None = None, pending: bool = False,
                     limit: int = 200, offset: int = 0):
        stmt = select(FaceSample)
        if pending:
            stmt = stmt.where(FaceSample.identity_id.is_(None))
        elif identity_id:
            stmt = stmt.where(FaceSample.identity_id == identity_id)
        return list(session.scalars(stmt.order_by(FaceSample.created_at.desc())
                                    .offset(offset).limit(limit)).all())

    def assign_sample(self, session, sample_id: str, identity_id: str) -> FaceSample:
        s = session.get(FaceSample, sample_id)
        if s is None:
            raise LookupError(f"sample not found: {sample_id}")
        self.get_identity(session, identity_id)
        s.identity_id = identity_id
        repository.audit(session, "sample.assign", entity_type="sample", entity_id=sample_id,
                         detail={"identity_id": identity_id})
        session.commit()
        return s

    def delete_sample(self, session, sample_id: str) -> None:
        s = session.get(FaceSample, sample_id)
        if s is None:
            raise LookupError(f"sample not found: {sample_id}")
        touched: set[str] = set()
        for e in list(s.embeddings):
            if e.index_key is not None:
                touched.add(e.model_id)
                self.indexes.remove(e.model_id, [e.index_key])
        self._unlink_sample_files(s)
        repository.audit(session, "sample.delete", entity_type="sample", entity_id=sample_id)
        session.delete(s)
        session.commit()
        for m in touched:
            self.indexes.save(m)

    # ---------- index admin ----------
    def rebuild_index(self, session, model_id: str) -> dict:
        keys, vecs, dim = repository.all_vectors_for_model(session, model_id)
        if len(keys) == 0:
            self.indexes.drop(model_id)
            return {"model_id": model_id, "count": 0, "message": "index cleared (no embeddings)"}
        self.indexes.rebuild(model_id, keys, vecs)
        return {"model_id": model_id, "count": int(len(keys)), "dim": int(dim)}

    # ---------- files ----------
    def _unlink_sample_files(self, s: FaceSample) -> None:
        for rel in (s.original_path, s.aligned_path):
            if not rel:
                continue
            p = self.cfg.data_dir / rel
            try:
                if p.exists():
                    p.unlink()
            except OSError:
                pass

    # ---- Phase 6 additions ---------------------------------------------------
    @property
    def quality_kwargs(self) -> dict:
        return dict(self._qkw)

    def add_pending_face(self, session, image_bgr, face, aligned, emb, model_id, q, *,
                         source_type: str, source_ref: str | None) -> str:
        """Store one pre-processed face as a pending (unassigned) sample."""
        sid, key, vec = self._store_face(session, image_bgr, face, aligned, emb, model_id, q,
                                         None, source_type, source_ref,
                                         image_bgr.shape[1], image_bgr.shape[0])
        repository.audit(session, "sample.pending", "sample", sid,
                         {"source_type": source_type, "source_ref": source_ref})
        session.commit()
        self.indexes.add(model_id, np.asarray([key], dtype="int64"), vec[None])
        return sid

    def purge_pending(self, session, older_than_days: int) -> int:
        """Data-retention: delete unassigned samples older than N days (doc §13.5)."""
        cutoff = datetime.now(timezone.utc) - timedelta(days=int(older_than_days))
        rows = session.scalars(select(FaceSample).where(
            FaceSample.identity_id.is_(None), FaceSample.created_at < cutoff)).all()
        touched = set()
        for s in rows:
            for e in list(s.embeddings):
                if e.index_key is not None:
                    touched.add(e.model_id)
                    self.indexes.remove(e.model_id, [e.index_key])
            self._unlink_sample_files(s)
            session.delete(s)
        repository.audit(session, "pending.purge", "sample", None,
                         {"count": len(rows), "days": int(older_than_days)})
        session.commit()
        for m in touched:
            self.indexes.save(m)
        return len(rows)
