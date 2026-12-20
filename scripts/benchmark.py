"""Phase 1 / Task 4: multi-pipeline comparison orchestrator.
Outputs (design doc 阶段1):
	model_benchmark/
	├── recognition_results.csv     per-pair rows for every pipeline
	├── gpu_performance.csv         load time / latency / VRAM per pipeline
	└── benchmark_report.md         aggregated comparison table
"""
from __future__ import annotations
import argparse
import csv
import sys
import time
from pathlib import Path
import numpy as np
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))
from app.core.config import AppConfig                      # noqa: E402
from app.models.registry import ModelRegistry              # noqa: E402
from training.evaluation.evaluate_verification import (    # noqa: E402
	evaluate_pairs, load_csv_pairs, load_lfw_pairs, summarize)
def gpu_used_mb():
	try:
		import pynvml
		pynvml.nvmlInit()
		info = pynvml.nvmlDeviceGetMemoryInfo(pynvml.nvmlDeviceGetHandleByIndex(0))
		return round(info.used / 1024 / 1024, 1)
	except Exception:
		return None
def latency(pipeline, repeats: int = 30) -> dict:
	aligned = np.random.randint(0, 255, (112, 112, 3), np.uint8)
	for _ in range(5):
		pipeline.embedder.extract_aligned(aligned)          # warmup
	ts = []
	for _ in range(repeats):
		t0 = time.perf_counter()
		pipeline.embedder.extract_aligned(aligned)
		ts.append(time.perf_counter() - t0)
	ms = np.asarray(ts) * 1000.0
	return {"embed_mean_ms": round(float(ms.mean()), 2),
			"embed_p50_ms": round(float(np.percentile(ms, 50)), 2),
			"embed_p95_ms": round(float(np.percentile(ms, 95)), 2)}
def main() -> None:
	ap = argparse.ArgumentParser()
	ap.add_argument("--pipelines", nargs="+", help="pipeline names; omit = all configured")
	ap.add_argument("--lfw-dir"); ap.add_argument("--pairs-file"); ap.add_argument("--pairs-csv")
	ap.add_argument("--limit", type=int, default=None)
	ap.add_argument("--outdir", default=None)
	args = ap.parse_args()
	cfg = AppConfig()
	registry = ModelRegistry(cfg)
	names = args.pipelines or list(cfg.get("pipelines", {}).keys())
	outdir = Path(args.outdir or cfg.benchmark_dir)
	outdir.mkdir(parents=True, exist_ok=True)
	if args.pairs_csv:
		pairs = load_csv_pairs(Path(args.pairs_csv))
	elif args.lfw_dir and args.pairs_file:
		pairs = load_lfw_pairs(Path(args.lfw_dir), Path(args.pairs_file))
	else:
		pairs = None
	perf, all_rows, summaries = [], [], []
	for name in names:
		print(f"\n=== pipeline: {name} ===")
		t0 = time.perf_counter()
		try:
			pipe = registry.build_pipeline(name)
		except Exception as e:
			print(f"[skip] {name}: {e}")
			continue
		row = {"pipeline": name, "detector": pipe.detector.model_id,
				"embedder": pipe.embedder.model_id, "embedding_dim": pipe.embedder.embedding_dim,
				"load_sec": round(time.perf_counter() - t0, 2),
				"gpu_mem_used_mb": gpu_used_mb(), **latency(pipe)}
		if pairs:
			rows, sims, labels, elapsed = evaluate_pairs(pipe, pairs, limit=args.limit)
			s = summarize(name, len(pairs), sims, labels, elapsed)
			summaries.append(s)
			for r in rows:
				r["pipeline"] = name
			all_rows.extend(rows)
			row.update({k: v for k, v in s.items() if k != "pipeline"})
			print(f"  accuracy_best={s.get('accuracy_best')} eer={s.get('eer')} "
					f"tar@1e-3={s.get('tar_far_0p001')} tar@1e-2={s.get('tar_far_0p01')}")
		perf.append(row)
	if all_rows:
		with open(outdir / "recognition_results.csv", "w", newline="", encoding="utf-8") as f:
			w = csv.DictWriter(f, fieldnames=sorted({k for r in all_rows for k in r}))
			w.writeheader()
			w.writerows(all_rows)
	if perf:
		with open(outdir / "gpu_performance.csv", "w", newline="", encoding="utf-8") as f:
			w = csv.DictWriter(f, fieldnames=list(perf[0].keys()))
			w.writeheader()
			w.writerows(perf)
	smap = {s["pipeline"]: s for s in summaries}
	def g(s, k):
		v = s.get(k)
		return "" if v is None else v
	lines = ["# LocalFaceLab Phase 1 benchmark report", "",
				f"generated: {time.strftime('%Y-%m-%d %H:%M:%S')}", "",
				"| pipeline | pairs (eval/total) | TAR@FAR=1e-3 | TAR@FAR=1e-2 | EER | acc(best) | embed p50 ms | load s |",
				"|---|---|---|---|---|---|---|---|"]
	for p in perf:
		s = smap.get(p["pipeline"], {})
		lines.append(f"| {p['pipeline']} | {g(s, 'pairs_evaluated')}/{g(s, 'pairs_total')} "
						f"| {g(s, 'tar_far_0p001')} | {g(s, 'tar_far_0p01')} | {g(s, 'eer')} "
						f"| {g(s, 'accuracy_best')} | {p['embed_p50_ms']} | {p['load_sec']} |")
	(outdir / "benchmark_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
	print(f"\nreport -> {outdir / 'benchmark_report.md'}")
if __name__ == "__main__":
	main()