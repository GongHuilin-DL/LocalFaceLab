"""PyTorch embedder backends for the official AdaFace / MagFace repos.
Both repos are clone-only (not pip packages). Clone them into third_party/
and download the checkpoints manually (see docs/PHASE1_GUIDE.md):
	git clone https://github.com/mk-minchul/AdaFace.git  third_party/AdaFace
	git clone https://github.com/IrvingMeng/MagFace.git  third_party/MagFace
NOTE: MagFace repo ships a top-level `models/` package which shadows nothing of
ours (ours is `app.models`), but keep this in mind when adding more clones.
"""
from __future__ import annotations
import sys
from pathlib import Path
import numpy as np
import torch
import torch.nn.functional as F
from app.models.base import ColorOrder, FaceEmbedder
from app.vision.preprocessing import make_blob
class TorchEmbedder(FaceEmbedder):
	def __init__(self, framework: str, arch: str, weights: Path, code_path: Path,
					color_order: str = "bgr", mean: float = 127.5, std: float = 127.5,
					device: str | None = None, model_id: str | None = None):
		self.framework = framework
		self.model_id = model_id or f"{framework}-{arch}"
		self.color_order = ColorOrder(color_order.lower())
		self.mean, self.std = float(mean), float(std)
		self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")
		code_path = Path(code_path).resolve()
		if not code_path.exists():
			raise FileNotFoundError(
				f"{framework} source code not found at {code_path}. Clone the official repo first:\n"
				f"  AdaFace: git clone https://github.com/mk-minchul/AdaFace.git <path>\n"
				f"  MagFace: git clone https://github.com/IrvingMeng/MagFace.git <path>"
			)
		if str(code_path) not in sys.path:
			sys.path.insert(0, str(code_path))
		self._model = self._build(arch, Path(weights))
		self._model.to(self.device).eval()
		with torch.inference_mode():                     # shape probe -> real embedding_dim
			dummy = torch.zeros(1, 3, 112, 112, device=self.device)
			self.embedding_dim = int(self._forward(dummy).shape[1])
	def _build(self, arch: str, weights: Path):
		if not weights.exists():
			raise FileNotFoundError(
				f"checkpoint not found: {weights}\n"
				f"Download it manually from the {self.framework} repo README and update configs/models.yaml."
			)
		sd = torch.load(str(weights), map_location="cpu")
		if isinstance(sd, dict) and "state_dict" in sd:
			sd = sd["state_dict"]
		sd = {k[7:] if k.startswith("module.") else k: v for k, v in sd.items()}
		if self.framework == "adaface":
			from net.adaface import build_model          # mk-minchul/AdaFace: net/adaface.py
			model = build_model(arch)
			model.load_state_dict(sd, strict=True)
			return model
		if self.framework == "magface":
			import models.iresnet as iresnet             # IrvingMeng/MagFace: models/iresnet.py
			model = getattr(iresnet, arch)()
			model.load_state_dict(sd, strict=True)
			return model
		raise ValueError(f"unknown framework: {self.framework}")
	def _forward(self, x: torch.Tensor) -> torch.Tensor:
		if self.framework == "adaface" and hasattr(self._model, "backbone"):
			return self._model.backbone(x)               # margin head not needed at inference
		out = self._model(x)
		if isinstance(out, (tuple, list)):
			out = out[0]
		return out
	def extract_aligned(self, aligned_bgr: np.ndarray) -> np.ndarray:
		blob = make_blob(aligned_bgr, self.color_order, self.mean, self.std)
		x = torch.from_numpy(blob).to(self.device)
		with torch.inference_mode():
			feat = self._forward(x)
		if feat.ndim > 2:
			feat = feat.flatten(1)
		return F.normalize(feat, dim=1)[0].float().cpu().numpy().astype(np.float32)