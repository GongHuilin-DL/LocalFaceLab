"""1:1 verification benchmark (Phase 1, Tasks 3-4).
Inputs:
- LFW:        --lfw-dir + --pairs-file   (official pairs.txt, 10 folds, 3000 pos + 3000 neg)
- Generic CSV: --pairs-csv  rows: image_a,image_b,label(1|0)
Usage:
	python training/evaluation/evaluate_verification.py --pipeline buffalo_l ^
		--lfw-dir data/datasets/lfw/lfw_funneled --pairs-file data/datasets/lfw/pairs.txt
Undetected / unreadable pairs are EXCLUDED from metrics and counted in the
summary (design doc 13.4: failures must stay diagnosable, not silently scored).
"""
from __future__ import annotations
import argparse
import csv
import json
import sys
import time
from pathlib import Path
import cv2
import numpy as np
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))
from app.core.config import AppConfig                      # noqa: E402
from app.models.registry import ModelRegistry              # noqa: E402
from app.vision.quality import assess_face                 # noqa: E402
from training.evaluation import metrics as M               # noqa: E402
def _imread(path: Path) -> np.ndarray:
	data = np.fromfile(str(path), dtype=np.uint8)          # unicode-safe on Windows
	img = cv2.imdecode(data, cv2.IMREAD_COLOR)
	if img is None:
		raise IOError(f"cannot decode image: {path}")
	return img
def load_lfw_pairs(lfw_dir: Path, pairs_file: Path):
	pairs = []
	lines = [ln.strip() for ln in pairs_file.read_text().splitlines() if ln.strip()]
	for ln in lines[1:]:                                   # skip "10 300" header
		parts = ln.split()
		if len(parts) == 3:                                # match: Name n1 n2
			name, n1, n2 = parts
			pairs.append((lfw_dir / name / f"{name}_{int(n1):04d}.jpg",
							lfw_dir / name / f"{name}_{int(n2):04d}.jpg", 1))
		elif len(parts) == 4:                              # mismatch: Name1 n1 Name2 n2
			a = lfw_dir / parts[0] / f"{parts[0]}_{int(parts[1]):04d}.jpg"
			b = lfw_dir / parts[2] / f"{parts[2]}_{int(parts[3]):04d}.jpg"
			pairs.append((a, b, 0))
		else:
			raise ValueError(f"unrecognized pairs.txt line: {ln!r}")
	return pairs
def load_csv_pairs(csv_path: Path):
	pairs = []
	with open(csv_path, newline="", encoding="utf-8") as f:
		for row in csv.DictReader(f):
			pairs.append((Path(row["image_a"]), Path(row["image_b"]), int(row["label"])))
	return pairs
def best_face_embedding(pipeline, image_bgr: np.ndarray):
	"""Highest-score face -> align -> quality -> embed.
	Returns (embedding|None, det_score, quality_score, reason).
	"""
	faces = pipeline.detect(image_bgr)
	if not faces:
		return None, 0.0, 0.0, "no_face"
	face = faces[0]
	aligned = pipeline.align(image_bgr, face)
	q = assess_face(aligned, face.landmarks5, face.det_score, **pipeline.quality_kwargs)
	emb = pipeline.embedder.extract_aligned(aligned)
	return emb, float(face.det_score), float(q.score), "ok"
def evaluate_pairs(pipeline, pairs, limit: int | None = None):
	if limit:
		pairs = pairs[:limit]
	rows, sims, labels = [], [], []
	t0 = time.perf_counter()
	for i, (pa, pb, label) in enumerate(pairs, 1):
		rec = {"pair_id": i, "image_a": str(pa), "image_b": str(pb), "label": label}
		try:
			ea, sa, qa, ra = best_face_embedding(pipeline, _imread(pa))
		except Exception as e:
			ea, sa, qa, ra = None, 0.0, 0.0, f"read_error_a: {e}"
		try:
			eb, sb, qb, rb = best_face_embedding(pipeline, _imread(pb))
		except Exception as e:
			eb, sb, qb, rb = None, 0.0, 0.0, f"read_error_b: {e}"
		if ea is None or eb is None:
			rec.update(status="excluded", reason_a=ra, reason_b=rb)
			rows.append(rec)
			continue
		s = M.cosine(ea, eb)
		rec.update(status="ok", similarity=s, det_score_a=sa, det_score_b=sb,
					quality_a=qa, quality_b=qb)
		rows.append(rec)
		sims.append(s)
		labels.append(label)
	elapsed = time.perf_counter() - t0
	return rows, np.asarray(sims, np.float64), np.asarray(labels, int), elapsed
def summarize(pipeline_name: str, total: int, sims: np.ndarray, labels: np.ndarray, elapsed: float) -> dict:
	pos, neg = sims[labels == 1], sims[labels == 0]
	res = {"pipeline": pipeline_name, "pairs_total": total,
			"pairs_evaluated": int(sims.size), "pairs_excluded": int(total - sims.size),
			"elapsed_sec": round(elapsed, 3)}
	if sims.size == 0 or pos.size == 0 or neg.size == 0:
		res["error"] = "not enough evaluable pairs after detection"
		return res
	for far, v in M.tar_at_far(pos, neg, fars=(1e-3, 1e-2, 1e-1)).items():
		key = f"tar_far_{far:g}".replace(".", "p")
		if v.get("tar") is None:
			res[key] = None
			res[key.replace("tar_", "note_")] = v.get("note")
		else:
			res[key] = round(v["tar"], 4)
			res[key.replace("tar_", "thr_")] = round(v["threshold"], 4)
	eer, uthr = M.eer(pos, neg)
	res["eer"], res["eer_threshold"] = round(eer, 4), round(uthr, 4)
	far, tar, thr = M.roc_points(pos, neg)
	acc = ((pos[None, :] >= thr[:, None]).sum(1) + (neg[None, :] < thr[:, None]).sum(1)) / sims.size
	i = int(acc.argmax())
	res["accuracy_best"], res["accuracy_threshold"] = round(float(acc[i]), 4), round(float(thr[i]), 4)
	res["sim_mean_pos"], res["sim_mean_neg"] = round(float(pos.mean()), 4), round(float(neg.mean()), 4)
	return res
def main() -> None:
	ap = argparse.ArgumentParser(description="1:1 verification benchmark")
	ap.add_argument("--pipeline", required=True)
	ap.add_argument("--lfw-dir"); ap.add_argument("--pairs-file")
	ap.add_argument("--pairs-csv")
	ap.add_argument("--limit", type=int, default=None, help="smoke-test: only first N pairs")
	args = ap.parse_args()
	cfg = AppConfig()
	pipeline = ModelRegistry(cfg).build_pipeline(args.pipeline)
	if args.pairs_csv:
		pairs = load_csv_pairs(Path(args.pairs_csv))
	elif args.lfw_dir and args.pairs_file:
		pairs = load_lfw_pairs(Path(args.lfw_dir), Path(args.pairs_file))
	else:
		raise SystemExit("provide --lfw-dir + --pairs-file, or --pairs-csv")
	rows, sims, labels, elapsed = evaluate_pairs(pipeline, pairs, limit=args.limit)
	summary = summarize(args.pipeline, len(pairs), sims, labels, elapsed)
	outdir = cfg.benchmark_dir / "verification" / args.pipeline
	outdir.mkdir(parents=True, exist_ok=True)
	with open(outdir / "pairs.csv", "w", newline="", encoding="utf-8") as f:
		w = csv.DictWriter(f, fieldnames=sorted({k for r in rows for k in r}))
		w.writeheader()
		w.writerows(rows)
	labels_arr = np.asarray(labels)
	pos, neg = sims[labels_arr == 1], sims[labels_arr == 0]
	if pos.size and neg.size:
		far, tar, thr = M.roc_points(pos, neg)
		with open(outdir / "roc.csv", "w", newline="", encoding="utf-8") as f:
			w = csv.writer(f)
			w.writerow(["threshold", "far", "tar"])
			w.writerows(zip(thr, far, tar))
	(outdir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
	print(f"\n=== verification: {args.pipeline} ===")
	for k, v in summary.items():
		print(f"  {k}: {v}")
	print(f"outputs -> {outdir}")
if __name__ == "__main__":
	main()