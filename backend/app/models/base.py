"""Unified model interfaces for LocalFaceLab.

Phase-1 contract: detector and embedder are separate, swappable components;
every backend implements the same interface so benchmarks compare models
under identical alignment + matching logic.

AnalyzedFace bundles detection + alignment + quality + embedding, and exposes
`bbox / landmarks5 / det_score` as passthrough properties, so it can be used
anywhere a DetectedFace is expected (align / embed_face / assess_face / ...).
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum

import numpy as np

from app.vision.alignment import align_face
from app.vision.quality import QualityMetrics


class ColorOrder(str, Enum):
    RGB = "rgb"
    BGR = "bgr"


@dataclass
class DetectedFace:
    bbox: np.ndarray          # float32 (4,) x1,y1,x2,y2 in source image coords
    landmarks5: np.ndarray    # float32 (5,2)
    det_score: float

    @property
    def width(self) -> float:
        return float(self.bbox[2] - self.bbox[0])

    @property
    def height(self) -> float:
        return float(self.bbox[3] - self.bbox[1])


@dataclass
class AnalyzedFace:
    face: DetectedFace
    aligned: np.ndarray                    # (size,size,3) uint8 BGR
    quality: QualityMetrics
    embedding: np.ndarray | None = None    # L2-normalized float32

    # ---- passthrough: AnalyzedFace is a drop-in wherever DetectedFace works ----
    @property
    def bbox(self) -> np.ndarray:
        return self.face.bbox

    @property
    def landmarks5(self) -> np.ndarray:
        return self.face.landmarks5

    @property
    def det_score(self) -> float:
        return self.face.det_score

    @property
    def width(self) -> float:
        return self.face.width

    @property
    def height(self) -> float:
        return self.face.height


class FaceDetector(ABC):
    model_id: str = "abstract"

    @abstractmethod
    def detect(self, image_bgr: np.ndarray, max_num: int = 0) -> list[DetectedFace]:
        """Detect faces. max_num=0 means unlimited. Results sorted by det_score desc."""
        raise NotImplementedError


class FaceEmbedder(ABC):
    model_id: str = "abstract"
    embedding_dim: int = 512
    color_order: ColorOrder = ColorOrder.RGB

    @abstractmethod
    def extract_aligned(self, aligned_bgr: np.ndarray) -> np.ndarray:
        """Embed an already-aligned (112x112) BGR image. Returns L2-normalized 1-D vector."""
        raise NotImplementedError

    def extract(self, image_bgr: np.ndarray, face, size: int = 112) -> np.ndarray:
        """Convenience: align (accepts DetectedFace or AnalyzedFace) then embed."""
        aligned = align_face(image_bgr, face.landmarks5, size)
        return self.extract_aligned(aligned)
