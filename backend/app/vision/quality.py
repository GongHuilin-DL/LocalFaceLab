"""Heuristic face quality assessment (v1).

Coarse proxies suitable for *filtering* (reject obviously bad faces before
embedding). Not a replacement for a learned quality model (MagFace feature
norm / dedicated QA networks are the Phase-6 upgrade path).

约定：keyword-only 阈值参数名必须与 core.config.QualitySettings 的字段名
完全一致，这样 asdict(cfg.quality) 可以直接 ** 展开（tests/test_quality_signature.py
守护此约定）。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np


@dataclass
class QualityMetrics:
    det_score: float
    interocular_px: float
    sharpness: float          # variance of Laplacian on the aligned crop
    brightness: float
    contrast: float
    yaw_ratio: float          # |nose.x - eye_mid.x| / interocular, ~0 frontal
    roll_deg: float
    pitch_ratio_dev: float    # deviation of eye->mouth vertical ratio from template
    score: float              # overall 0..1 heuristic
    warnings: list[str] = field(default_factory=list)


# ArcFace 112x112 template: eyes y≈51.6, mouth y≈92.28, interocular≈35.24
_TEMPLATE_EYE_MOUTH_RATIO = (92.2848 - 51.59885) / 35.2372  # ≈ 1.1546


def assess_face(aligned_bgr, landmarks5, det_score: float, *,
                det_score_min: float = 0.50,
                interocular_min_px: float = 28.0,
                sharpness_min: float = 35.0,
                yaw_ratio_max: float = 0.30) -> QualityMetrics:
    kps = np.asarray(landmarks5, dtype=np.float64)
    interocular = float(np.linalg.norm(kps[1] - kps[0]))

    gray = cv2.cvtColor(aligned_bgr, cv2.COLOR_BGR2GRAY)
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    brightness = float(gray.mean())
    contrast = float(gray.std())

    eye_mid = (kps[0] + kps[1]) / 2.0
    yaw_ratio = float(abs(kps[2][0] - eye_mid[0]) / max(interocular, 1e-6))

    dx = float(kps[1][0] - kps[0][0])
    dy = float(kps[1][1] - kps[0][1])
    roll = float(np.degrees(np.arctan2(dy, dx)))
    roll = min(abs(roll), 180.0 - abs(roll))

    mouth_mid = (kps[3] + kps[4]) / 2.0
    pitch_ratio = float((mouth_mid[1] - eye_mid[1]) / max(interocular, 1e-6))
    pitch_dev = pitch_ratio - _TEMPLATE_EYE_MOUTH_RATIO

    warnings: list[str] = []
    if det_score < det_score_min:
        warnings.append("low_det_score")
    if interocular < interocular_min_px:
        warnings.append("small_face")
    if sharpness < sharpness_min:
        warnings.append("blurry")
    if yaw_ratio > yaw_ratio_max:
        warnings.append("large_yaw")
    if brightness < 40 or brightness > 220:
        warnings.append("extreme_brightness")

    s_det = float(np.clip(det_score / 0.9, 0.0, 1.0))
    s_size = float(np.clip(interocular / (interocular_min_px * 2.0), 0.0, 1.0))
    s_sharp = float(np.clip(sharpness / (sharpness_min * 3.0), 0.0, 1.0))
    s_pose = float(np.clip(1.0 - yaw_ratio / max(yaw_ratio_max * 2.0, 1e-6), 0.0, 1.0))
    score = float(np.clip((s_det * s_size * s_sharp * s_pose) ** 0.25, 0.0, 1.0))

    return QualityMetrics(
        det_score=float(det_score),
        interocular_px=interocular,
        sharpness=sharpness,
        brightness=brightness,
        contrast=contrast,
        yaw_ratio=yaw_ratio,
        roll_deg=roll,
        pitch_ratio_dev=pitch_dev,
        score=score,
        warnings=warnings,
    )
