"""InsightFace ONNX 后端（SCRFD 检测 + ArcFace 嵌入）。

与原版 models 对齐的实现要点：
- 检测：insightface.model_zoo 的 RetinaFace/SCRFD（免 torch），按实际 detect
  签名探测 input_size / det_thresh，兼容 insightface 两代 API；
- 嵌入：包原生预处理 get_feat（RGB、(x-127.5)/127.5）—— 不要喂 BGR；
- Provider 策略：
  1) 按已安装的 onnxruntime 构建"清洗"providers（CPU 版收到 CUDA 请求直接过滤）；
  2) CUDA EP 初始化失败自动回退 CPUExecutionProvider；
  3) insightface 自身的 EP retry 作最后兜底。
"""
from __future__ import annotations

import inspect
import logging
from pathlib import Path

import numpy as np

from app.models.base import BaseDetector, BaseEmbedder, ColorOrder, DetectedFace

logger = logging.getLogger("facelab.ort")

_CPU = "CPUExecutionProvider"
_CUDA = "CUDAExecutionProvider"


def ort_providers(prefer_gpu: bool = True) -> list[str]:
    """按已安装的 onnxruntime 构建决定默认 providers。"""
    try:
        import onnxruntime as ort
    except ImportError:
        return [_CPU]
    avail = ort.get_available_providers()
    if prefer_gpu and _CUDA in avail:
        return [_CUDA, _CPU]
    return [_CPU]


def get_model_with_fallback(path, providers=None):
    """model_zoo.get_model，带 provider 清洗 + CUDA 失败回退。"""
    p = Path(path)
    if not p.exists():
        raise ValueError(
            f"模型权重缺失: {p}（请按 docs/USER_GUIDE_zh_CN.md 合规获取并放置）")
    from insightface.model_zoo import model_zoo

    providers = list(providers) if providers else ort_providers(prefer_gpu=True)
    try:
        import onnxruntime as _ort
        avail = set(_ort.get_available_providers())
        providers = [x for x in providers if x in avail] or [_CPU]
    except ImportError:
        providers = [_CPU]

    try:
        return model_zoo.get_model(str(p), providers=providers)
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        if "CUDA" in msg or "cuda" in msg:
            logger.warning(
                "CUDAExecutionProvider 初始化失败，回退到 CPUExecutionProvider。"
                "如需 GPU 推理，请安装与 onnxruntime-gpu 版本匹配的 CUDA/cuDNN 运行库。(原因: %s)",
                (msg.splitlines() or [""])[0],
            )
            return model_zoo.get_model(str(p), providers=[_CPU])
        raise


class InsightFaceDetector(BaseDetector):
    def __init__(self, model_id: str, onnx_path: Path, providers=None, ctx_id: int = 0,
                 det_size=(640, 640), det_thresh: float = 0.5,
                 nms_thresh: float = 0.4, num_anchors: int = 2):
        self.model_id = model_id
        self.det_size = tuple(int(v) for v in det_size)
        self.det_thresh = float(det_thresh)
        self.nms_thresh = float(nms_thresh)
        self.num_anchors = int(num_anchors)
        self._model = get_model_with_fallback(onnx_path, providers)
        self._model.prepare(ctx_id, det_size=self.det_size, det_thresh=self.det_thresh)
        # 某些 insightface 版本会忽略 prepare 的未知 kwargs —— 关键属性手工兜底
        if getattr(self._model, "input_size", None) is None:
            self._model.input_size = self.det_size
        self._model.det_thresh = self.det_thresh
        # insightface >=0.7.3 的 detect 需要显式 input_size；旧版签名没有该参数
        # —— 按实际签名探测，兼容两代 API。
        self._detect_params = set(inspect.signature(self._model.detect).parameters.keys())

    @property
    def session(self):
        """底层 ort.InferenceSession（兼容按 ONNX 会话访问的代码）。"""
        return self._model.session

    def detect(self, image_bgr, max_num: int = 0) -> list[DetectedFace]:
        kwargs = {"max_num": int(max_num)}
        if "input_size" in self._detect_params:
            kwargs["input_size"] = self.det_size
        if "det_thresh" in self._detect_params:
            kwargs["det_thresh"] = self.det_thresh
        if "threshold" in self._detect_params:
            kwargs["threshold"] = self.det_thresh
        ret = self._model.detect(image_bgr, **kwargs)
        if ret is None:
            return []
        bboxes, kpss = ret
        if bboxes is None or kpss is None:
            return []
        bboxes = np.asarray(bboxes, dtype=np.float32).reshape(-1, 5)
        kpss = np.asarray(kpss, dtype=np.float32).reshape(-1, 5, 2)
        faces: list[DetectedFace] = []
        for box, kps in zip(bboxes, kpss):
            faces.append(DetectedFace(
                bbox=box[:4].astype(np.float32),
                landmarks5=kps.astype(np.float32),
                det_score=float(box[4]),
            ))
        faces.sort(key=lambda f: f.det_score, reverse=True)
        return faces


class InsightFaceEmbedder(BaseEmbedder):
    """原生预处理 ArcFace embedder（get_feat 内部完成 RGB + 归一化输入变换）。"""

    def __init__(self, model_id: str, onnx_path: Path, providers=None,
                 mean: float = 127.5, std: float = 127.5, ctx_id: int = 0):
        self.model_id = model_id
        self.color_order = ColorOrder.RGB   # 文档用途：native get_feat 内部已按 RGB 处理
        self.mean, self.std = float(mean), float(std)
        if abs(self.mean - 127.5) > 1e-6 or abs(self.std - 127.5) > 1e-6:
            raise ValueError(
                f"embedder {model_id!r}: 原生 get_feat 固定使用 (x-127.5)/127.5，"
                "配置里的 mean/std 与之一致才能使用；不同值请改用 ONNX 管线注册")
        self._model = get_model_with_fallback(onnx_path, providers)
        self._model.prepare(ctx_id)
        if getattr(self._model, "input_size", None) is None:
            self._model.input_size = (112, 112)
        self.input_size = tuple(self._model.input_size)
        self.embedding_dim = 512

    @property
    def session(self):
        return self._model.session

    def extract_aligned(self, aligned_bgr) -> np.ndarray:
        feat = self._model.get_feat([aligned_bgr])
        v = np.asarray(feat, dtype=np.float32).reshape(-1)
        n = float(np.linalg.norm(v))
        if n < 1e-6 or not np.isfinite(n):
            raise RuntimeError(
                f"recognizer returned invalid feature (norm={n}); check alignment/input"
            )
        return (v / n).astype(np.float32)
