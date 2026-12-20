"""GPU pipeline holder: one instance per pipeline, built lazily, serialized by a lock (doc §11.2)."""
from __future__ import annotations

import logging
import threading

import numpy as np

from app.core.config import AppConfig
from app.models.registry import ModelRegistry

logger = logging.getLogger("facelab.face")


def _qdict(q):
    return {"det_score": q.det_score, "interocular_px": q.interocular_px, "sharpness": q.sharpness,
            "brightness": q.brightness, "contrast": q.contrast, "yaw_ratio": q.yaw_ratio,
            "roll_deg": q.roll_deg, "score": q.score, "warnings": list(q.warnings)}


class FaceService:
    def __init__(self, cfg: AppConfig, registry: ModelRegistry):
        self.cfg = cfg
        self.registry = registry
        self._lock = threading.RLock()
        self._pipelines: dict[str, object] = {}
        self.active_name = cfg.api.default_pipeline
        self.ready = False

    @property
    def pipeline_names(self) -> list[str]:
        return list((self.cfg.get("pipelines") or {}).keys())

    def _get_pipeline(self, name: str):
        with self._lock:
            pipe = self._pipelines.get(name)
            if pipe is None:
                pipe = self.registry.build_pipeline(name)
                self._pipelines[name] = pipe
            return pipe

    def set_active(self, name: str) -> str:
        if name not in self.pipeline_names:
            raise ValueError(f"unknown pipeline: {name}; available: {self.pipeline_names}")
        self._get_pipeline(name)  # build now to fail fast on missing weights
        self.active_name = name
        return name

    def analyze(self, image_bgr, *, max_num: int = 0, embed: bool = True, pipeline_name: str | None = None):
        name = pipeline_name or self.active_name
        with self._lock:
            pipe = self._get_pipeline(name)
            return name, pipe.analyze(image_bgr, max_num=max_num, embed=embed)

    def embed_face(self, image_bgr, face):
        """align + extract for one detected face under the active pipeline."""
        with self._lock:
            pipe = self._get_pipeline(self.active_name)
            aligned = pipe.align(image_bgr, face)
            emb = pipe.embedder.extract_aligned(aligned)
            return aligned, emb, self.active_name

    def detect(self, image_bgr, max_num: int = 0):
        return self.analyze(image_bgr, max_num=max_num, embed=False)[1]

    def verify(self, image_a, image_b, threshold: float | None = None) -> dict:
        thr = float(threshold if threshold is not None else self.cfg.api.verify_threshold)
        _, fa = self.analyze(image_a, max_num=1)
        _, fb = self.analyze(image_b, max_num=1)
        if not fa or not fb:
            return {"matched": None, "similarity": None, "threshold": thr, "error": "no_face"}
        sim = float(np.dot(fa[0].embedding, fb[0].embedding))
        return {"matched": bool(sim >= thr), "similarity": sim, "threshold": thr}

    def embed_preview(self, image_bgr, face_index: int = 0) -> dict:
        _, faces = self.analyze(image_bgr, embed=True)
        if not faces:
            return {"error": "no_face"}
        faces = sorted(faces, key=lambda f: f.quality.det_score, reverse=True)
        af = faces[min(face_index, len(faces) - 1)]
        return {"model_id": self.active_name, "dim": int(af.embedding.shape[0]),
                "preview": [round(float(x), 4) for x in af.embedding[:8]], "quality": _qdict(af.quality)}

    def warmup(self) -> None:
        try:
            self.analyze(np.zeros((320, 320, 3), np.uint8), max_num=1, embed=True)
            self.ready = True
            logger.info("pipeline '%s' warmup ok", self.active_name)
        except Exception:
            logger.exception("pipeline warmup failed; API starts degraded until models are available")
            self.ready = False

    def extract_aligned_only(self, aligned_bgr):
        """Embed an already-aligned crop with the ACTIVE model (identity import path)."""
        with self._lock:
            pipe = self._get_pipeline(self.active_name)
            return pipe.embedder.extract_aligned(aligned_bgr), self.active_name

    # ==== v0.5 追加：供聚类/迁移服务定位当前管线 ====
    # def active_pipeline_obj(self):
    #     """当前激活的管线对象；未激活时抛 LookupError。"""
    #     pipe = getattr(self, "active", None)
    #     if pipe is not None:
    #         return pipe
    #     name = getattr(self, "active_name", None)
    #     if name and getattr(self, "registry", None) is not None:
    #         return self.registry.pipelines[name]
    #     raise LookupError("no active pipeline")

    # ==== v0.5 追加（本轮加固）：供聚类/迁移服务定位当前管线 ====
    def active_pipeline_obj(self):
        """当前激活的管线对象；未激活时抛 LookupError。不依赖 registry 公共属性。"""
        pipe = getattr(self, "active", None)
        if pipe is not None:
            return pipe
        name = getattr(self, "active_name", None)
        reg = getattr(self, "registry", None)
        if name and reg is not None:
            store = getattr(reg, "_pipelines", None)   # ModelRegistry 的实际存储属性
            if isinstance(store, dict) and name in store:
                return store[name]
            try:
                return reg.build_pipeline(name)
            except Exception as e:
                raise LookupError(f"pipeline {name!r} unavailable: {e}")
        raise LookupError("no active pipeline")

