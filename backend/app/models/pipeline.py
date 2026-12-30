"""End-to-end pipeline: detect -> align -> quality -> embed (order fixed)."""
from __future__ import annotations
import numpy as np
from app.models.base import AnalyzedFace, DetectedFace, FaceDetector, FaceEmbedder
from app.vision.alignment import align_face
from app.vision.quality import QualityMetrics, assess_face
class FacePipeline:
	def __init__(self, detector: FaceDetector, embedder: FaceEmbedder,
					align_size: int = 112, quality_kwargs: dict | None = None):
		self.detector = detector
		self.embedder = embedder
		self.align_size = align_size
		self.quality_kwargs = quality_kwargs or {}
	def detect(self, image_bgr: np.ndarray, max_num: int = 0) -> list[DetectedFace]:
		return self.detector.detect(image_bgr, max_num=max_num)
	def align(self, image_bgr: np.ndarray, face: DetectedFace) -> np.ndarray:
		return align_face(image_bgr, face.landmarks5, self.align_size)
	def analyze(self, image_bgr: np.ndarray, max_num: int = 0, *,
				embed: bool = True, quality_kwargs: dict | None = None) -> list[AnalyzedFace]:
		out: list[AnalyzedFace] = []
		for face in self.detector.detect(image_bgr, max_num=max_num):
			aligned = self.align(image_bgr, face)
			q = assess_face(aligned, face.landmarks5, face.det_score,
							**(quality_kwargs or self.quality_kwargs))
			emb = self.embedder.extract_aligned(aligned) if embed else None
			out.append(AnalyzedFace(face=face, aligned=aligned, quality=q, embedding=emb))
		return out