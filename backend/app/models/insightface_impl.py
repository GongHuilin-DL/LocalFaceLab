"""InsightFace ONNX 后端（SCRFD 检测 + ArcFace 嵌入）。

- 检测：insightface.model_zoo 的 RetinaFace/SCRFD（免 torch）。
- 嵌入：包原生预处理 get_feat（RGB、(x-127.5)/127.5）—— 不要喂 BGR。
- Provider 策略：
  1) 先按已安装的 onnxruntime 构建"清洗"providers（CPU 版收到 CUDA 请求直接过滤）；
  2) CUDA EP 初始化失败自动回退 CPUExecutionProvider；
  3) insightface 自身的 EP retry 作最后兜底。
"""
from __future__ import annotations

import inspect
import logging

import numpy as np

from app.models.base import ColorOrder, DetectedFace, FaceDetector, FaceEmbedder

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
    from insightface.model_zoo import model_zoo

    providers = list(providers) if providers else ort_providers(prefer_gpu=True)
    try:
        import onnxruntime as _ort
        avail = set(_ort.get_available_providers())
        providers = [p for p in providers if p in avail] or [_CPU]
    except ImportError:
        providers = [_CPU]

    try:
        return model_zoo.get_model(str(path), providers=providers)
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        if "CUDA" in msg or "cuda" in msg:
            logger.warning(
                "CUDAExecutionProvider 初始化失败，回退到 CPUExecutionProvider。"
                "如需 GPU 推理，请安装与 onnxruntime-gpu 版本匹配的 CUDA/cuDNN 运行库。(原因: %s)",
                (msg.splitlines() or [""])[0],
            )
            return model_zoo.get_model(str(path), providers=[_CPU])
        raise


class InsightFaceDetector(FaceDetector):
    def __init__(self, model_path, providers=None, ctx_id=0,
                 det_size=(640, 640), det_thresh=0.5, model_id="insightface-scrfd"):
        self.model_id = model_id
        self.det_size = tuple(int(v) for v in det_size)
        self.det_thresh = float(det_thresh)
        self._model = get_model_with_fallback(model_path, providers)
        self._model.prepare(ctx_id, det_size=self.det_size, det_thresh=self.det_thresh)
        # 某些 insightface 版本会忽略 prepare 的未知 kwargs —— 关键属性手工兜底
        if getattr(self._model, "input_size", None) is None:
            self._model.input_size = self.det_size
        self._model.det_thresh = self.det_thresh
        # insightface >=0.7.3 的 detect 需要显式 input_size；旧版签名没有该参数
        # —— 按实际签名探测，兼容两代 API。
        self._detect_params = set(inspect.signature(self._model.detect).parameters.keys())

    def detect(self, image_bgr, max_num=0) -> list[DetectedFace]:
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


class InsightFaceEmbedder(FaceEmbedder):
    """原生预处理 ArcFace embedder（get_feat 内部完成 RGB + 归一化输入变换）。"""

    def __init__(self, model_path, providers=None, ctx_id=0, model_id="insightface-arcface"):
        self.model_id = model_id
        self.color_order = ColorOrder.RGB   # 文档用途：native get_feat 内部已按 RGB 处理
        self.embedding_dim = 512
        self._model = get_model_with_fallback(model_path, providers)
        self._model.prepare(ctx_id)
        if getattr(self._model, "input_size", None) is None:
            self._model.input_size = (112, 112)
        self.input_size = tuple(self._model.input_size)

    def extract_aligned(self, aligned_bgr) -> np.ndarray:
        feat = self._model.get_feat([aligned_bgr])
        v = np.asarray(feat, dtype=np.float32).reshape(-1)
        n = float(np.linalg.norm(v))
        if n < 1e-6 or not np.isfinite(n):
            raise RuntimeError(
                f"recognizer returned invalid feature (norm={n}); check alignment/input"
            )
        return (v / n).astype(np.float32)
