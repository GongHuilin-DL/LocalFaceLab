"""Verification (1:1) and open-set identification (1:N) metrics.
Conventions follow the design doc:
- 1:1 reports TAR@FAR (FMR/FNMR style), EER, ROC, best accuracy.
- 1:N reports FPIR/FNIR (NIST FRTE-style) plus closed-set Rank-k.
- Scores are cosine similarities of L2-normalized embeddings in [-1, 1].
- When FAR/FPIR targets fall below measurement resolution (target * n < 1),
	we return None + a note instead of fabricating a number.
"""
from __future__ import annotations
import math
import numpy as np
def cosine(a: np.ndarray, b: np.ndarray) -> float:
	"""Cosine of two (already L2-normalized) vectors."""
	return float(np.dot(np.asarray(a, np.float64), np.asarray(b, np.float64)))
def similarity_matrix(E: np.ndarray) -> np.ndarray:
	"""E: (n,d) L2-normalized -> (n,n) cosine matrix."""
	return np.asarray(E, np.float64) @ np.asarray(E, np.float64).T
def tar_at_far(pos_scores, neg_scores, fars=(1e-3, 1e-2, 1e-1)) -> dict:
	pos = np.asarray(pos_scores, np.float64)
	neg = np.asarray(neg_scores, np.float64)
	n = neg.size
	neg_desc = np.sort(neg)[::-1]
	out: dict[float, dict] = {}
	for far in fars:
		if n == 0 or far * n < 1.0:
			out[far] = {"tar": None, "threshold": None,
						"note": f"FAR={far} below resolution with {n} impostor pairs (need >= {math.ceil(1 / far)})"}
			continue
		k = math.ceil(far * n)                       # largest threshold with empirical FMR <= far
		thr = float(neg_desc[k - 1])
		out[far] = {"tar": float((pos >= thr).mean()), "threshold": thr}
	return out
def eer(pos_scores, neg_scores) -> tuple[float, float]:
	"""(eer, threshold) via vectorized threshold scan."""
	pos = np.sort(np.asarray(pos_scores, np.float64))
	neg = np.sort(np.asarray(neg_scores, np.float64))
	cand = np.unique(np.concatenate([pos, neg]))
	fmr = 1.0 - np.searchsorted(neg, cand, side="right") / max(neg.size, 1)   # P(neg >= t)
	fnmr = np.searchsorted(pos, cand, side="left") / max(pos.size, 1)         # P(pos < t)
	err = np.maximum(fmr, fnmr)
	i = int(np.argmin(err))
	return float(err[i]), float(cand[i])
def roc_points(pos_scores, neg_scores, n_points: int = 256):
	"""(far, tar, threshold) triplets, high -> low threshold."""
	pos = np.sort(np.asarray(pos_scores, np.float64))
	neg = np.sort(np.asarray(neg_scores, np.float64))
	thr = np.unique(np.concatenate([pos, neg]))[::-1]
	if thr.size > n_points:
		thr = thr[np.unique(np.linspace(0, thr.size - 1, n_points).astype(int))]
	far = 1.0 - np.searchsorted(neg, thr, side="left") / max(neg.size, 1)
	tar = 1.0 - np.searchsorted(pos, thr, side="left") / max(pos.size, 1)
	return far, tar, thr
def fnir_at_fpir(known_sims, unknown_sims, known_hits, fpirs=(0.003, 0.01)) -> dict:
	"""known_hits[i]: top-1 identity was correct for known probe i (threshold-independent).
	FNIR(t) = P(top1 wrong OR top_sim < t | known)
	FPIR(t) = P(top_sim >= t | unknown)
	"""
	ks = np.asarray(known_sims, np.float64)
	us = np.asarray(unknown_sims, np.float64)
	hits = np.asarray(known_hits, bool)
	out: dict[float, dict] = {}
	for fpir in fpirs:
		n = us.size
		if n == 0 or fpir * n < 1.0:
			out[fpir] = {"fnir": None, "threshold": None,
							"note": f"FPIR={fpir} below resolution with {n} unknown probes (need >= {math.ceil(1 / fpir)})"}
			continue
		k = math.ceil(fpir * n)
		t = float(np.sort(us)[::-1][k - 1])
		fnir = float(np.mean(~hits | (ks < t)))
		out[fpir] = {"fnir": fnir, "threshold": t}
	return out