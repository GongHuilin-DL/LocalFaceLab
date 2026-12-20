"""Guard: config dataclass fields must map 1:1 to downstream kwargs.

Root cause of the 'interocular_min_px' drift: QualitySettings 字段名与
assess_face() 签名不一致，**asdict(cfg.quality) 展开时才炸。此测试把该约定
锁死，避免同类问题再次发生。
"""
import inspect
from dataclasses import asdict

import numpy as np

from app.core.config import QualitySettings
from app.vision.alignment import ARCFACE_112_TEMPLATE
from app.vision.quality import assess_face

_EXPECTED_POSITIONAL = {"aligned_bgr", "landmarks5", "det_score"}


def test_quality_settings_kwargs_are_accepted_by_assess_face():
    kwargs = asdict(QualitySettings())
    params = inspect.signature(assess_face).parameters
    missing = [k for k in kwargs if k not in params]
    assert not missing, (
        f"QualitySettings.{missing} 不是 assess_face 的合法 kwarg —— "
        "quality.py 签名与 core.config.QualitySettings 漂移"
    )
    unexpected = [k for k in params
                  if k not in kwargs and k not in _EXPECTED_POSITIONAL]
    assert not unexpected, f"assess_face 存在无配置来源的阈值参数: {unexpected}"


def test_assess_face_runs_with_default_config():
    rng = np.random.default_rng(0)
    img = rng.integers(0, 255, (112, 112, 3), dtype=np.uint8)
    q = assess_face(img, ARCFACE_112_TEMPLATE, 0.9, **asdict(QualitySettings()))
    assert 0.0 <= q.score <= 1.0
    assert isinstance(q.warnings, list)
