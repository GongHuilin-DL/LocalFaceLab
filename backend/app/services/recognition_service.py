"""1:N open-set recognition + 1:1 verification against a stored identity."""
from __future__ import annotations

import numpy as np
from sqlalchemy import select

from app.core.config import AppConfig
from app.database.models import FaceEmbedding, FaceSample


class RecognitionService:
    def __init__(self, cfg: AppConfig, face_service, search_engine):
        self.cfg = cfg
        self.faces = face_service
        self.search = search_engine

    def recognize(self, session, image_bgr, *, face_index: int | None = None,
                  top_k: int | None = None) -> dict:
        model_id, faces = self.faces.analyze(image_bgr, embed=True)
        if not faces:
            return {"status": "no_face", "model_id": model_id, "face": None, "candidates": []}
        if face_index is not None:
            if not (0 <= face_index < len(faces)):
                raise ValueError(f"face_index out of range (0..{len(faces) - 1})")
            af = faces[face_index]
        else:
            af = faces[0]  # detector already sorts by det_score desc
        q = af.quality
        reasons = []
        if q.det_score < self.cfg.quality.det_score_min:
            reasons.append("low_det_score")
        if q.score < self.cfg.search.min_quality_score:
            reasons.append("low_quality")
        face_info = {"bbox": [float(x) for x in af.face.bbox], "det_score": q.det_score,
                     "quality_score": q.score, "warnings": list(q.warnings)}
        if reasons:
            return {"status": "quality_rejected", "reasons": reasons, "model_id": model_id,
                    "face": face_info, "candidates": []}
        res = self.search.search(session, model_id, af.embedding, top_k=top_k)
        return {"status": res["decision"], "model_id": model_id, "face": face_info,
                "candidates": res["candidates"], "total": res["total"],
                "aggregation": res["aggregation"],
                "thresholds": {"match": self.cfg.search.match_threshold,
                               "candidate": self.cfg.search.candidate_threshold}}

    def verify_identity(self, session, identity_id: str, image_bgr) -> dict:
        model_id, faces = self.faces.analyze(image_bgr, embed=True)
        if not faces:
            return {"status": "no_face", "model_id": model_id, "similarity": None, "matched": False}
        af = faces[0]
        rows = session.execute(
            select(FaceEmbedding.vector)
            .join(FaceSample, FaceEmbedding.sample_id == FaceSample.id)
            .where(FaceSample.identity_id == identity_id,
                   FaceEmbedding.model_id == model_id)).all()
        if not rows:
            return {"status": "no_templates", "model_id": model_id,
                    "similarity": None, "matched": False}
        vecs = np.stack([np.frombuffer(r[0], dtype=np.float32) for r in rows])
        sim = float(np.max(vecs @ af.embedding))  # multi-template max aggregation
        return {"status": "ok", "model_id": model_id, "similarity": sim,
                "matched": bool(sim >= self.cfg.api.verify_threshold), "templates": len(rows)}
