"""Open-set 1:N identification benchmark (FPIR/FNIR + closed-set Rank-k).
CSV inputs (one header row):
- gallery: image_path,identity_id     (>=1 rows per identity)
- probes : image_path,identity_id     (identity not present in gallery => unknown probe)
Usage:
	python training/evaluation/evaluate_identification.py --pipeline buffalo_l ^
		--gallery data/datasets/myset/gallery.csv --probes data/datasets/myset/probes.csv
"""
from __future__ import annotations
import argparse
import csv
import json
import sys
from pathlib import Path
import numpy as np
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))
from app.core.config import AppConfig                          # noqa: E402
from app.models.registry import ModelRegistry                  # noqa: E402
from training.evaluation import metrics as M                   # noqa: E402
from training.evaluation.evaluate_verification import _imread, best_face_embedding  # noqa: E402
def load_rows(path: Path) -> list[tuple[Path, str]]:
	out = []
	with open(path, newline="", encoding="utf-8") as f:
		for row in csv.DictReader(f):
			out.append((Path(row["image_path"]), str(row["identity_id"])))
	return out
def aggregate(sims_row: np.ndarray, members: list[np.ndarray], mode: str, topk: int) -> np.ndarray:
	vals = []
	for idx in members:
		v = sims_row[idx]
		if mode == "max":
			vals.append(v.max())
		elif mode == "mean":
			vals.append(v.mean())
		elif mode == "topk_mean":
			vals.append(np.sort(v)[::-1][:topk].mean())
		else:
			raise ValueError(f"unknown aggregation: {mode}")
	return np.asarray(vals, np.float64)
def main() -> None:
	ap = argparse.ArgumentParser(description="open-set 1:N identification benchmark")
	ap.add_argument("--pipeline", required=True)
	ap.add_argument("--gallery", required=True)
	ap.add_argument("--probes", required=True)
	ap.add_argument("--agg", default="max", choices=["max", "mean", "topk_mean"])
	ap.add_argument("--topk", type=int, default=3)
	args = ap.parse_args()
	cfg = AppConfig()
	pipeline = ModelRegistry(cfg).build_pipeline(args.pipeline)
	# ---- gallery ---------------------------------------------------------
	g_ids: list[str] = []
	g_feats: list[np.ndarray] = []
	skipped = 0
	for path, ident in load_rows(Path(args.gallery)):
		try:
			emb, _, _, _ = best_face_embedding(pipeline, _imread(path))
		except Exception:
			skipped += 1
			continue
		if emb is None:
			skipped += 1
			continue
		g_feats.append(emb)
		g_ids.append(ident)
	if not g_feats:
		raise SystemExit("gallery is empty after detection - nothing to evaluate")
	G = np.vstack(g_feats)
	uniq = sorted(set(g_ids))
	members = [np.where(np.asarray(g_ids) == u)[0] for u in uniq]
	print(f"gallery: {len(g_feats)} templates / {len(uniq)} identities (skipped {skipped})")
	# ---- probes ----------------------------------------------------------
	rows = []
	for path, true_id in load_rows(Path(args.probes)):
		rec = {"image_path": str(path), "true_identity": true_id}
		try:
			emb, det, qscore, reason = best_face_embedding(pipeline, _imread(path))
		except Exception as e:
			emb, det, qscore, reason = None, 0.0, 0.0, f"error: {e}"
		if emb is None:
			rec.update(status="excluded", reason=reason, quality_score=qscore)
			rows.append(rec)
			continue
		sims = G @ emb
		agg = aggregate(sims, members, args.agg, args.topk)
		order = np.argsort(agg)[::-1]
		is_known = true_id in uniq
		top1 = uniq[int(order[0])]
		true_idx = uniq.index(true_id) if is_known else None
		rank = int(np.where(order == true_idx)[0][0]) + 1 if is_known and true_idx in order else None
		rec.update(status="ok", is_known=is_known, top1_identity=top1,
					top1_similarity=float(agg[order[0]]),
					top1_hit=bool(is_known and top1 == true_id),
					rank_of_true=rank,
					top5_hit=bool(is_known and true_idx in order[:5]),
					det_score=det, quality_score=qscore)
		rows.append(rec)
	ok = [r for r in rows if r["status"] == "ok"]
	known = [r for r in ok if r["is_known"]]
	unknown = [r for r in ok if not r["is_known"]]
	summary: dict = {"pipeline": args.pipeline, "gallery_identities": len(uniq),
						"gallery_templates": int(G.shape[0]), "aggregation": args.agg,
						"probes_total": len(rows), "probes_known": len(known),
						"probes_unknown": len(unknown), "probes_excluded": len(rows) - len(ok)}
	if known:
		summary["rank1"] = round(float(np.mean([r["top1_hit"] for r in known])), 4)
		summary["rank5"] = round(float(np.mean([r["top5_hit"] for r in known])), 4)
		summary["mean_rank_of_true"] = round(float(np.mean([r["rank_of_true"] for r in known if r["rank_of_true"]])), 2) \
			if any(r["rank_of_true"] for r in known) else None
	fnir = M.fnir_at_fpir([r["top1_similarity"] for r in known],
							[r["top1_similarity"] for r in unknown],
							[r["top1_hit"] for r in known], fpirs=(0.003, 0.01))
	summary["fnir_at_fpir"] = {str(k): v for k, v in fnir.items()}
	outdir = cfg.benchmark_dir / "identification" / args.pipeline
	outdir.mkdir(parents=True, exist_ok=True)
	with open(outdir / "probes.csv", "w", newline="", encoding="utf-8") as f:
		w = csv.DictWriter(f, fieldnames=sorted({k for r in rows for k in r}))
		w.writeheader()
		w.writerows(rows)
	(outdir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
	print(f"\n=== identification: {args.pipeline} ===")
	print(json.dumps(summary, indent=2, ensure_ascii=False))
	print(f"outputs -> {outdir}")
if __name__ == "__main__":
	main()