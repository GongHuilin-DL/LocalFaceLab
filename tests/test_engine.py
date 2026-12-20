"""Integration smoke test with real buffalo_l models (skipped when not downloaded).

Runs on CPUExecutionProvider when CUDA/cuDNN DLLs are unavailable (see
insightface_impl.get_model_with_fallback); GPU acceleration is optional here.
"""
import numpy as np
import pytest

from app.core.config import AppConfig
from app.models.registry import ModelRegistry


def _buffalo_available(cfg: AppConfig) -> bool:
    return (
        cfg.insightface_model_path("buffalo_l", "det_10g.onnx").exists()
        and cfg.insightface_model_path("buffalo_l", "w600k_r50.onnx").exists()
    )


@pytest.mark.skipif(not _buffalo_available(AppConfig()), reason="buffalo_l not downloaded")
def test_pipeline_smoke():
    pipe = ModelRegistry(AppConfig()).build_pipeline("buffalo_l")

    # 1) detect on random noise: 0 or more faces are both acceptable
    img = np.random.randint(0, 255, (480, 640, 3), np.uint8)
    faces = pipe.detect(img)
    assert isinstance(faces, list), f"detect() must return a list, got {type(faces)}"

    # 2) embedding contract: 1-D, dim=512, L2-normalized
    emb = np.asarray(pipe.embedder.extract_aligned(
        np.random.randint(0, 255, (112, 112, 3), np.uint8)))
    assert emb.ndim == 1, f"embedding must be 1-D, got shape {emb.shape}"
    assert emb.shape[0] == 512, f"embedding dim={emb.shape[0]}, expected 512"
    n = float(np.linalg.norm(emb))
    assert abs(n - 1.0) < 1e-3, f"L2 norm={n}, expected ~1.0 (embedding must be L2-normalized)"

    # 3) end-to-end analyze (detect + align + quality + embed)
    analyzed = pipe.analyze(img, embed=True)
    assert isinstance(analyzed, list)
    for af in analyzed:
        assert af.embedding is not None, "analyze(embed=True) must produce embeddings"
        assert af.quality is not None
        assert 0.0 <= af.quality.score <= 1.0
