"""内建 fake 管线：无权重、确定性，用于测试与本机开发自检。

README 声明「以及用于测试的 fake 管线」，但 configs/models.yaml 一度缺少该
注册项，导致该能力名存实亡；registry 现在把它作为内建管线补齐。
"""
from __future__ import annotations

import hashlib

import numpy as np

from app.models.base import (BaseDetector, BaseEmbedder, ColorOrder, DetectedFace,
                             FacePipeline, normalized)
from app.vision.alignment import ARCFACE_112_TEMPLATE


class FakeDetector(BaseDetector):
    model_id = "fake-detector"

    def detect(self, image_bgr: np.ndarray, max_num: int = 0) -> list[DetectedFace]:
        h, w = image_bgr.shape[:2]
        side = max(8.0, min(h, w) * 0.5)
        cx, cy = w / 2.0, h / 2.0
        bbox = np.array([cx - side / 2, cy - side / 2, cx + side / 2, cy + side / 2],
                        dtype=np.float32)
        kps = ARCFACE_112_TEMPLATE * (side / 112.0) + np.array(
            [cx - side / 2, cy - side / 2], dtype=np.float64)
        return [DetectedFace(bbox=bbox, landmarks5=kps.astype(np.float32), det_score=0.95)]


class FakeEmbedder(BaseEmbedder):
    model_id = "fake-embedder"
    embedding_dim = 16
    color_order = ColorOrder.RGB

    def extract_aligned(self, aligned_bgr: np.ndarray) -> np.ndarray:
        seed = int(hashlib.sha1(np.ascontiguousarray(aligned_bgr).tobytes()).hexdigest()[:8], 16)
        return normalized(np.random.default_rng(seed).normal(size=self.embedding_dim))


class FakePipeline(FacePipeline):
    """fake 管线的对齐图带确定性纹理，保证质量门控（sharpness）可通过。"""

    def align(self, image_bgr: np.ndarray, face) -> np.ndarray:
        seed = int(hashlib.sha1(np.ascontiguousarray(image_bgr).tobytes()).hexdigest()[:8], 16)
        rng = np.random.default_rng(seed)
        return rng.integers(0, 255, (self.align_size, self.align_size, 3), dtype=np.uint8)


def build_fake_pipeline(model_id: str, quality_settings, dim: int = 16) -> FacePipeline:
    emb = FakeEmbedder()
    emb.embedding_dim = int(dim)
    return FakePipeline(model_id, FakeDetector(), emb, quality_settings)
