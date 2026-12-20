"""5-point similarity alignment to the ArcFace 112x112 template.
Template values are the canonical InsightFace ArcFace coordinates. The Umeyama
estimator below matches skimage SimilarityTransform (used by insightface's
norm_crop), keeping our crops numerically consistent with the pretrained models.
"""
from __future__ import annotations
import cv2
import numpy as np
# left eye, right eye, nose tip, mouth left, mouth right
ARCFACE_112_TEMPLATE = np.array(
	[
		[38.2946, 51.6963],
		[73.5318, 51.5014],
		[56.0252, 71.7366],
		[41.5493, 92.3655],
		[70.7299, 92.2041],
	],
	dtype=np.float64,
)
def similarity_transform(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
	"""Least-squares similarity transform mapping src -> dst (Umeyama).
	Returns a 2x3 affine matrix for cv2.warpAffine.
	"""
	src = np.asarray(src, dtype=np.float64)
	dst = np.asarray(dst, dtype=np.float64)
	if src.shape != dst.shape or src.ndim != 2 or src.shape[1] != 2:
		raise ValueError("src/dst must be equal-shape (N,2) point sets")
	n = src.shape[0]
	src_mean, dst_mean = src.mean(axis=0), dst.mean(axis=0)
	src_c, dst_c = src - src_mean, dst - dst_mean
	cov = (dst_c.T @ src_c) / n
	d = np.ones(2, dtype=np.float64)
	if np.linalg.det(cov) < 0:          # reflection guard (should not occur on faces)
		d[1] = -1.0
	U, S, Vh = np.linalg.svd(cov)
	R = U @ np.diag(d) @ Vh
	var_src = float((src_c ** 2).sum() / n)
	scale = float((S @ d) / var_src) if var_src > 1e-12 else 1.0
	M = np.eye(3, dtype=np.float64)
	M[:2, :2] = scale * R
	M[:2, 2] = dst_mean - scale * (R @ src_mean)
	return M[:2, :]
def align_face(image_bgr: np.ndarray, landmarks5: np.ndarray, size: int = 112) -> np.ndarray:
	if len(landmarks5) != 5:
		raise ValueError(f"expected 5 landmarks, got {len(landmarks5)}")
	template = ARCFACE_112_TEMPLATE * (size / 112.0)
	M = similarity_transform(np.asarray(landmarks5, dtype=np.float64), template)
	return cv2.warpAffine(
		image_bgr, M.astype(np.float32), (size, size),
		flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0,
	)