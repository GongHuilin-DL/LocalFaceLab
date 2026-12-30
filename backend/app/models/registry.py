"""Factory: configs/models.yaml entries -> detector / embedder / pipeline objects."""
from __future__ import annotations
from dataclasses import asdict
from pathlib import Path
from app.core.config import AppConfig
from app.models.insightface_impl import InsightFaceDetector, InsightFaceEmbedder
from app.models.pipeline import FacePipeline
from app.models.torch_impl import TorchEmbedder
class ModelRegistry:
	def __init__(self, cfg: AppConfig, device: str | None = None):
		self.cfg = cfg
		self.device = device
		self._detectors: dict[str, object] = {}
		self._embedders: dict[str, object] = {}
		self._pipelines: dict[str, FacePipeline] = {}
	# -- internals ---------------------------------------------------------
	def _require(self, path: Path, what: str, hint: str) -> None:
		if not path.exists():
			raise FileNotFoundError(
				f"{what} file not found: {path}\n"
				f"fix: {hint}"
			)
	def _resolve(self, value: str | Path) -> Path:
		return self.cfg.resolve(value)
	# -- builders ----------------------------------------------------------
	def build_detector(self, name: str):
		if name in self._detectors:
			return self._detectors[name]
		d = self.cfg.get("detectors", {}).get(name)
		if d is None:
			raise KeyError(f"unknown detector '{name}'. configured: {list(self.cfg.get('detectors', {}))}")
		if d.get("kind") != "insightface":
			raise NotImplementedError(f"detector kind '{d.get('kind')}' not supported yet")
		path = self.cfg.insightface_model_path(d["package"], d["det_model"])
		self._require(path, f"detector '{name}'",
						f"python scripts/download_models.py --package {d['package']}")
		det = InsightFaceDetector(path, providers=d.get("providers"),
									det_size=tuple(d.get("det_size", (640, 640))),
									det_thresh=d.get("det_thresh", 0.5), model_id=name)
		self._detectors[name] = det
		return det
	def build_embedder(self, name: str):
		if name in self._embedders:
			return self._embedders[name]
		d = self.cfg.get("embedders", {}).get(name)
		if d is None:
			raise KeyError(f"unknown embedder '{name}'. configured: {list(self.cfg.get('embedders', {}))}")
		if d["kind"] == "insightface":
			path = self.cfg.insightface_model_path(d["package"], d["rec_model"])
			self._require(path, f"embedder '{name}'",
							f"python scripts/download_models.py --package {d['package']}")
			emb = InsightFaceEmbedder(path, providers=d.get("providers"), model_id=name)
		elif d["kind"] == "torch":
			weights = self._resolve(d["weights"])
			if not weights.exists():
				raise ValueError(
					f"embedder 权重文件不存在: {weights}\n"
					"→ 请下载对应权重放到上述路径（见 docs/MODEL_AND_DATA_LICENSES.md），"
					"或先使用 buffalo_l / antelopev2。"
				)

			self._require(weights, f"embedder '{name}' checkpoint",
							f"download the {d['framework']} checkpoint manually (see docs/PHASE1_GUIDE.md)")
			emb = TorchEmbedder(framework=d["framework"], arch=d.get("arch", ""),
								weights=weights, code_path=self._resolve(d["code_path"]),
								color_order=d.get("color_order", "bgr"),
								mean=d.get("mean", 127.5), std=d.get("std", 127.5),
								device=self.device, model_id=name)
		else:
			raise NotImplementedError(f"embedder kind '{d['kind']}' not supported")
		self._embedders[name] = emb
		return emb
	def build_pipeline(self, name: str) -> FacePipeline:
		if name in self._pipelines:
			return self._pipelines[name]
		p = self.cfg.get("pipelines", {}).get(name)
		if p is None:
			raise KeyError(f"unknown pipeline '{name}'. configured: {list(self.cfg.get('pipelines', {}))}")
		det = self.build_detector(p["detector"])
		emb = self.build_embedder(p["embedder"])
		pipe = FacePipeline(det, emb, quality_kwargs=asdict(self.cfg.quality))
		self._pipelines[name] = pipe
		return pipe