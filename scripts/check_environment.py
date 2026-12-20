"""Phase 1 / Task 1: verify environment before any model work. FAIL items block Phase 1."""
from __future__ import annotations
import importlib
import os
import platform
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
def check(name: str, fn):
	try:
		ok, detail = fn()
		status = "PASS" if ok else "WARN"
	except Exception as e:
		ok, detail, status = False, f"{type(e).__name__}: {e}", "FAIL"
	print(f"[{status:>4}] {name:<30} {detail}")
	return status
def main() -> None:
	print(f"python {platform.python_version()} @ {sys.executable}\n")
	statuses: list[str] = []
	statuses.append(check("python >= 3.10", lambda: (sys.version_info >= (3, 10), platform.python_version())))
	def _torch():
		import torch
		cuda = torch.cuda.is_available()
		if cuda:
			p = torch.cuda.get_device_properties(0)
			return True, f"torch {torch.__version__}, {p.name}, VRAM {p.total_memory / 1024**3:.1f} GB"
		return False, f"torch {torch.__version__}, CUDA NOT available (check driver / cu121 wheel)"
	statuses.append(check("torch + CUDA", _torch))
	def _ort():
		import onnxruntime as ort
		prov = ort.get_available_providers()
		ok = "CUDAExecutionProvider" in prov
		note = "" if ok else " (CPU EP fallback is OK for Phase 1; fix CUDA/cuDNN for speed)"
		return ok, f"onnxruntime {ort.__version__} providers={prov}{note}"
	statuses.append(check("onnxruntime providers", _ort))
	statuses.append(check("insightface package",
							lambda: (True, f"insightface {importlib.import_module('insightface').__version__}")))
	for mod in ("cv2", "PIL", "faiss", "fastapi", "uvicorn", "yaml", "numpy", "pydantic"):
		def _imp(m=mod):
			mobj = importlib.import_module(m)
			return True, getattr(mobj, "__version__", "ok")
		statuses.append(check(f"import {mod}", _imp))
	for d in (ROOT / "data", ROOT / "models", ROOT / "model_benchmark"):
		d.mkdir(parents=True, exist_ok=True)
		statuses.append(check(f"writable {d.name}", lambda p=d: (os.access(p, os.W_OK), str(p))))
	def _nvml():
		import pynvml
		pynvml.nvmlInit()
		info = pynvml.nvmlDeviceGetMemoryInfo(pynvml.nvmlDeviceGetHandleByIndex(0))
		return True, f"VRAM used {info.used / 1024**3:.2f} / {info.total / 1024**3:.1f} GB"
	check("pynvml GPU monitor (optional)", _nvml)
	fails = statuses.count("FAIL")
	print(f"\nsummary: {statuses.count('PASS')} PASS / {statuses.count('WARN')} WARN / {fails} FAIL")
	if fails:
		print("FAIL items must be fixed before Phase 1 model tests (see docs/PHASE1_GUIDE.md).")
		sys.exit(1)
if __name__ == "__main__":
	main()