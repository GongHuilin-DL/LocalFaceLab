"""Model input preprocessing.
CRITICAL (design doc, Phase 1 acceptance):
- InsightFace ArcFace ONNX models consume RGB, (x-127.5)/127.5
	(equivalent to cv2.blobFromImage(swapRB=True, mean=127.5, scale=1/127.5)).
- AdaFace official code consumes BGR, (x-127.5)/127.5 (no channel swap).
Swapping these silently degrades similarity without any error - this module is
the single place where color order / normalization decisions live.
"""
from __future__ import annotations
import numpy as np
from app.models.base import ColorOrder
INSIGHTFACE_MEAN = 127.5
INSIGHTFACE_STD = 127.5
def make_blob(aligned_bgr: np.ndarray, color_order: ColorOrder,
				mean: float = 127.5, std: float = 127.5) -> np.ndarray:
	"""(H,W,3) uint8 BGR -> (1,3,H,W) float32 model input."""
	img = aligned_bgr.astype(np.float32)
	if color_order == ColorOrder.RGB:
		img = img[:, :, ::-1]                      # BGR -> RGB
	img = (img - float(mean)) / float(std)
	return np.ascontiguousarray(img.transpose(2, 0, 1))[None, ...]