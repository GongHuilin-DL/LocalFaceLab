"""PyTorch embedder backends for the official AdaFace / MagFace repos.

与原版 models 对齐的实现要点：
- 支持官方仓库（third_party/AdaFace、third_party/MagFace）的 state_dict 权重：
  `torch.load` → 去 `module.` 前缀 → 构建官方网络 → `load_state_dict(strict=True)`；
- 通过 shape probe 得到真实 embedding_dim；
- 预处理统一走 vision.preprocessing.make_blob（官方 AdaFace=BGR，MagFace 配置可改）；
- 权重若只是 state_dict 而没有 framework/arch（无法构建网络），明确报错，
  绝不静默产出错误向量。

第三方仓库与权重均由使用者按各自许可手动获取，不随本仓库分发。
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

import numpy as np

from app.models.base import BaseEmbedder, ColorOrder, blob_for, normalized

logger = logging.getLogger("facelab.models.torch")


class TorchEmbedder(BaseEmbedder):
    def __init__(self, model_id: str, weights: Path, code_path: Path | None = None,
                 color_order: ColorOrder | str = ColorOrder.BGR,
                 mean: float = 127.5, std: float = 127.5,
                 device: str | None = None, framework: str | None = None,
                 arch: str | None = None):
        try:
            import torch
        except ImportError as e:
            raise ValueError("PyTorch 未安装，无法加载 torch 类 embedder") from e
        self.torch = torch
        self.model_id = model_id
        self.color_order = ColorOrder(color_order)
        self.mean, self.std = float(mean), float(std)
        self.framework = (framework or "").lower() or None
        self.arch = arch or ""
        self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")
        w = Path(weights)
        if not w.exists():
            raise ValueError(
                f"模型权重缺失: {w}（AdaFace/MagFace 权重需按官方许可手动获取；"
                f"代码仓库需放在 {code_path or 'third_party/'}）")
        cp = None
        if code_path is not None:
            cp = Path(code_path).resolve()
            if not cp.exists():
                raise FileNotFoundError(
                    f"{self.framework or 'torch'} source code not found at {cp}. "
                    "Clone the official repo first:\n"
                    "  AdaFace: git clone https://github.com/mk-minchul/AdaFace.git <path>\n"
                    "  MagFace: git clone https://github.com/IrvingMeng/MagFace.git <path>")
            if str(cp) not in sys.path:
                sys.path.insert(0, str(cp))
        model = self._build(self.arch, w)
        self._model = model.to(self.device).eval()
        self.model = self._model           # 兼容按 .model 访问的代码
        with torch.inference_mode():       # shape probe -> real embedding_dim
            dummy = torch.zeros(1, 3, 112, 112, device=self.device)
            out = self._forward(dummy)
            self.embedding_dim = int(out.shape[1] if out.ndim > 1 else out.shape[0])

    def _build(self, arch: str, weights: Path):
        torch = self.torch
        sd = torch.load(str(weights), map_location="cpu", weights_only=False)
        if isinstance(sd, dict) and "state_dict" in sd:
            sd = sd["state_dict"]
        if self.framework is None:
            # 无官方网络定义时只接受完整 nn.Module；state_dict 无法安全推断网络结构
            if not isinstance(sd, torch.nn.Module):
                raise ValueError(
                    f"{weights.name} 不是可直接推理的 nn.Module（多为 state_dict）；"
                    "请在 configs/models.yaml 的 embedders 中声明 framework / arch / code_path，"
                    "或改用 ONNX 管线注册（kind: insightface）")
            return sd
        if not isinstance(sd, dict):
            raise ValueError(f"{weights.name} 不是 state_dict，无法构建 {self.framework} 网络")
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

    def _forward(self, x):
        if self.framework == "adaface" and hasattr(self._model, "backbone"):
            return self._model.backbone(x)               # margin head not needed at inference
        out = self._model(x)
        if isinstance(out, (tuple, list)):
            out = out[0]
        return out

    def extract_aligned(self, aligned_bgr: np.ndarray) -> np.ndarray:
        blob = blob_for(self, aligned_bgr, self.mean, self.std)
        with self.torch.inference_mode():
            x = self.torch.from_numpy(blob).to(self.device)
            feat = self._forward(x)
        if feat.ndim > 2:
            feat = feat.flatten(1)
        return normalized(np.asarray(feat.detach().cpu()).reshape(-1))
