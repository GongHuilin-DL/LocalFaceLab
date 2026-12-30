"""模型管线注册表：按 configs/models.yaml 组装 detector + embedder。

契约（被 main.py / FaceService / ClusterService / scripts/benchmark.py 依赖）：
- build_pipeline(name) -> FacePipeline，未知管线抛 ValueError（API 映射为 400）；
- build_detector / build_embedder 为公开方法，组件按 key 缓存（原版契约）；
- 已构建管线缓存在 _pipelines（FaceService.active_pipeline_obj 读取该属性）；
- FacePipeline.model_id / FaceEmbedding.model_id 一律使用「管线名」，
  与 FaceService.active_name 一致，保证特征命名空间单一来源。
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path

from app.models.base import ColorOrder, FacePipeline

logger = logging.getLogger("facelab.registry")


class ModelRegistry:
    def __init__(self, cfg, device: str | None = None):
        self.cfg = cfg
        self.device = device
        self._detectors: dict[str, object] = {}
        self._embedders: dict[str, object] = {}
        self._pipelines: dict[str, FacePipeline] = {}
        self._lock = threading.RLock()

    @property
    def names(self) -> list[str]:
        return list((self.cfg.get("pipelines") or {}).keys())

    def _require(self, path: Path, what: str, hint: str) -> None:
        if not path.exists():
            # 原版抛 FileNotFoundError；这里用 ValueError 以匹配 API 的
            # ValueError/LookupError → 400 契约，避免缺权重时返回 500。
            raise ValueError(
                f"{what} file not found: {path}\n"
                f"fix: {hint}"
            )

    def _resolve(self, value: str | Path) -> Path:
        return self.cfg.resolve(value)

    # ---- 公开组件构建（原版契约，带缓存） --------------------------------
    def build_detector(self, name: str):
        with self._lock:
            if name in self._detectors:
                return self._detectors[name]
            det = self._build_detector(name, None)
            self._detectors[name] = det
            return det

    def build_embedder(self, name: str):
        with self._lock:
            if name in self._embedders:
                return self._embedders[name]
            emb = self._build_embedder(name, None)
            self._embedders[name] = emb
            return emb

    def build_pipeline(self, name: str) -> FacePipeline:
        with self._lock:
            if name in self._pipelines:
                return self._pipelines[name]
            specs = self.cfg.get("pipelines") or {}
            if name not in specs:
                raise ValueError(f"unknown pipeline: {name}; available: {self.names}")
            spec = specs[name] or {}
            detector = self.build_detector(spec.get("detector"))
            embedder = self.build_embedder(spec.get("embedder"))
            pipe = FacePipeline(name, detector, embedder, self.cfg.quality,
                                align_size=int(spec.get("align_size", 112)))
            self._pipelines[name] = pipe
            logger.info("pipeline '%s' ready: detector=%s embedder=%s dim=%s",
                        name, detector.model_id, embedder.model_id, embedder.embedding_dim)
            return pipe

    # ---- 组件构建 ---------------------------------------------------------
    def _label(self, pipeline_name: str | None, kind: str, key) -> str:
        return f"pipeline {pipeline_name!r}: " if pipeline_name else f"{kind} {key!r}: "

    def _build_detector(self, key: str | None, pipeline_name: str | None):
        specs = self.cfg.get("detectors") or {}
        spec = specs.get(key) if key else None
        if spec is None:
            raise ValueError(f"{self._label(pipeline_name, 'detector', key)}"
                             f"detector {key!r} 未在 configs/models.yaml 的 detectors 中声明")
        kind = (spec.get("kind") or "").lower()
        if kind == "fake":
            from app.models.fake_impl import FakeDetector
            return FakeDetector()
        if kind == "insightface":
            from app.models.insightface_impl import InsightFaceDetector
            pkg, fname = spec.get("package"), spec.get("det_model")
            if not pkg or not fname:
                raise ValueError(f"{self._label(pipeline_name, 'detector', key)}"
                                 "缺少 package/det_model 配置")
            path = self.cfg.insightface_model_path(pkg, fname)
            self._require(path, f"detector '{key}'",
                          f"python scripts/download_models.py --package {pkg}")
            return InsightFaceDetector(
                key, path, providers=spec.get("providers"),
                det_size=spec.get("det_size", [640, 640]),
                det_thresh=float(spec.get("det_thresh", 0.5)))
        raise ValueError(f"{self._label(pipeline_name, 'detector', key)}"
                         f"unsupported kind {kind!r}")

    def _build_embedder(self, key: str | None, pipeline_name: str | None):
        specs = self.cfg.get("embedders") or {}
        spec = specs.get(key) if key else None
        if spec is None:
            raise ValueError(f"{self._label(pipeline_name, 'embedder', key)}"
                             f"embedder {key!r} 未在 configs/models.yaml 的 embedders 中声明")
        kind = (spec.get("kind") or "").lower()
        if kind == "fake":
            from app.models.fake_impl import FakeEmbedder
            emb = FakeEmbedder()
            emb.embedding_dim = int(spec.get("dim", 16))
            return emb
        if kind == "insightface":
            from app.models.insightface_impl import InsightFaceEmbedder
            pkg, fname = spec.get("package"), spec.get("rec_model")
            if not pkg or not fname:
                raise ValueError(f"{self._label(pipeline_name, 'embedder', key)}"
                                 "缺少 package/rec_model 配置")
            path = self.cfg.insightface_model_path(pkg, fname)
            self._require(path, f"embedder '{key}'",
                          f"python scripts/download_models.py --package {pkg}")
            return InsightFaceEmbedder(key, path, providers=spec.get("providers"),
                                       mean=float(spec.get("mean", 127.5)),
                                       std=float(spec.get("std", 127.5)))
        if kind == "torch":
            from app.models.torch_impl import TorchEmbedder
            order = ColorOrder.BGR if str(spec.get("color_order", "bgr")).lower() == "bgr" \
                else ColorOrder.RGB
            w = str(spec.get("weights", ""))
            weights = self._resolve(w) if "{" in w else (self.cfg.root / w)
            code_path = (self.cfg.root / spec["code_path"]) if spec.get("code_path") else None
            framework = spec.get("framework")
            arch = spec.get("arch", "")
            if not framework or not arch:
                raise ValueError(
                    f"{self._label(pipeline_name, 'embedder', key)}"
                    "torch embedder 需要 framework / arch（见 configs/models.yaml），"
                    "否则无法从 state_dict 构建官方网络")
            if not Path(weights).exists():
                raise ValueError(
                    f"embedder 权重文件不存在: {weights}\n"
                    "→ 请下载对应权重放到上述路径（见 docs/MODEL_AND_DATA_LICENSES.md），"
                    "或先使用 buffalo_l / antelopev2。")
            return TorchEmbedder(key, weights, code_path=code_path, color_order=order,
                                 mean=float(spec.get("mean", 127.5)),
                                 std=float(spec.get("std", 127.5)),
                                 device=self.device, framework=framework, arch=arch)
        raise ValueError(f"{self._label(pipeline_name, 'embedder', key)}"
                         f"unsupported kind {kind!r}")
