"""人脸流水线的数据结构与基类契约（LocalFaceLab V1.0）。

设计约定（与 docs/USER_GUIDE_zh_CN.md、app/services/* 对齐）：
- DetectedFace：检测器输出的最小几何信息（原版含 width/height 便捷属性）；
- AnalyzedFace：检测 + 对齐 + 质量 +（可选）特征后的视图，
  同时代理 .face 的几何属性，使 analyze() 的结果可以直接传给
  FaceService.embed_face() / IngestService / IdentityService 的 face 形参；
- 一切 embedding 必须是 1-D、L2 归一化的 float32（余弦 == 内积）。

兼容性：本模块同时提供原版的 FaceDetector / FaceEmbedder / FacePipeline
（含 FaceEmbedder.extract 与 pipeline.quality_kwargs）与修复版所需的
BaseDetector / BaseEmbedder / FacePipeline(model_id, ...) 构造形式。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, is_dataclass
from enum import Enum

import numpy as np

from app.vision.alignment import align_face
from app.vision.quality import assess_face


class ColorOrder(str, Enum):
    """模型输入通道顺序。ArcFace/InsightFace=RGB；AdaFace 官方=BGR。"""
    RGB = "rgb"
    BGR = "bgr"


@dataclass
class DetectedFace:
    bbox: np.ndarray                 # (4,) x1,y1,x2,y2
    landmarks5: np.ndarray           # (5,2)
    det_score: float
    quality: object | None = None    # 可选：检测器侧已算好的质量

    @property
    def width(self) -> float:
        return float(self.bbox[2] - self.bbox[0])

    @property
    def height(self) -> float:
        return float(self.bbox[3] - self.bbox[1])


@dataclass
class AnalyzedFace:
    face: DetectedFace
    aligned: np.ndarray | None
    quality: object
    embedding: np.ndarray | None = None

    # ---- 几何代理：让 AnalyzedFace 可直接当作 face 使用 ----
    @property
    def bbox(self):
        return self.face.bbox

    @property
    def landmarks5(self):
        return self.face.landmarks5

    @property
    def det_score(self):
        return self.face.det_score

    @property
    def width(self):
        return self.face.width

    @property
    def height(self):
        return self.face.height


class BaseDetector:
    model_id: str = "base-detector"

    def detect(self, image_bgr: np.ndarray, max_num: int = 0) -> list[DetectedFace]:
        """Detect faces. max_num=0 means unlimited. Results sorted by det_score desc."""
        raise NotImplementedError


class BaseEmbedder:
    model_id: str = "base-embedder"
    embedding_dim: int = 0
    color_order: ColorOrder = ColorOrder.RGB

    def extract_aligned(self, aligned_bgr: np.ndarray) -> np.ndarray:
        """Embed an already-aligned (112x112) BGR image. Returns L2-normalized 1-D vector."""
        raise NotImplementedError

    def extract(self, image_bgr: np.ndarray, face, size: int = 112) -> np.ndarray:
        """Convenience: align (accepts DetectedFace or AnalyzedFace) then embed."""
        aligned = align_face(image_bgr, face.landmarks5, size)
        return self.extract_aligned(aligned)


# 原版公开类名（别名，保持 import 兼容）
FaceDetector = BaseDetector
FaceEmbedder = BaseEmbedder


class FacePipeline:
    """detector + align + quality + embedder 的组合。

    analyze() 只计算质量，不做质量门控（门控在 recognition_service /
    identity_service，按各自业务口径决定），与 README「检测、对齐、质量、
    特征提取与匹配相互独立」一致。

    支持两种构造形式：
    - FacePipeline(model_id, detector, embedder, quality_settings, align_size=112)
      （服务层/注册表使用；model_id = 管线名 = 特征命名空间）
    - FacePipeline(detector, embedder, align_size=112, quality_kwargs=None)
      （原版 app.models.pipeline 的构造形式）
    """

    def __init__(self, model_id_or_detector, detector_or_embedder=None,
                 embedder_or_align=None, quality_settings=None,
                 align_size: int = 112, *, quality_kwargs: dict | None = None):
        if isinstance(model_id_or_detector, str):
            self.model_id = model_id_or_detector
            self.detector = detector_or_embedder
            self.embedder = embedder_or_align
            self.align_size = int(align_size)
            qs = quality_settings
        else:
            self.detector = model_id_or_detector
            self.embedder = detector_or_embedder
            self.model_id = (f"{getattr(self.detector, 'model_id', 'det')}"
                             f"+{getattr(self.embedder, 'model_id', 'emb')}")
            self.align_size = int(embedder_or_align) if embedder_or_align is not None \
                else int(align_size)
            qs = quality_kwargs
        self.quality_settings = qs if qs is not None else {}
        if self.detector is None or self.embedder is None:
            raise ValueError("FacePipeline 需要 detector 与 embedder")

    @property
    def quality_kwargs(self) -> dict:
        """assess_face 的关键字参数（training/evaluation 与旧调用方依赖此属性）。"""
        qs = self.quality_settings
        if is_dataclass(qs) and not isinstance(qs, type):
            return asdict(qs)
        return dict(qs or {})

    @property
    def embedding_dim(self) -> int:
        return int(self.embedder.embedding_dim)

    def detect(self, image_bgr: np.ndarray, max_num: int = 0) -> list[DetectedFace]:
        return self.detector.detect(image_bgr, max_num=max_num)

    def align(self, image_bgr: np.ndarray, face) -> np.ndarray:
        return align_face(image_bgr, np.asarray(face.landmarks5, dtype=np.float64),
                          size=self.align_size)

    def analyze(self, image_bgr: np.ndarray, max_num: int = 0, *,
                embed: bool = True, quality_kwargs: dict | None = None) -> list[AnalyzedFace]:
        qkw = dict(quality_kwargs) if quality_kwargs is not None else self.quality_kwargs
        out: list[AnalyzedFace] = []
        for face in self.detect(image_bgr, max_num=max_num):
            aligned = self.align(image_bgr, face)
            q = getattr(face, "quality", None) or assess_face(
                aligned, face.landmarks5, float(face.det_score), **qkw)
            vec = normalized(self.embedder.extract_aligned(aligned)) if embed else None
            out.append(AnalyzedFace(face=face, aligned=aligned, quality=q, embedding=vec))
        out.sort(key=lambda a: float(a.det_score), reverse=True)
        return out


def normalized(vec: np.ndarray) -> np.ndarray:
    v = np.asarray(vec, dtype=np.float32).reshape(-1)
    n = float(np.linalg.norm(v))
    if n < 1e-8 or not np.isfinite(n):
        raise ValueError("无效特征向量")
    return (v / n).astype(np.float32)


def blob_for(embedder: BaseEmbedder, aligned_bgr: np.ndarray,
             mean: float = 127.5, std: float = 127.5) -> np.ndarray:
    # 延迟导入：preprocessing 依赖本模块的 ColorOrder，避免顶层循环导入
    from app.vision.preprocessing import make_blob
    return make_blob(aligned_bgr, embedder.color_order, mean=mean, std=std)
