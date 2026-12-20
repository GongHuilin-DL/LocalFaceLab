"""Download InsightFace model packages into models/recognition/insightface/<pkg>/.
- buffalo_l / antelopev2 come from the official GitHub release (v0.7).
- AdaFace / MagFace checkpoints are NOT downloadable by script (Google Drive /
	OneDrive): fetch them manually per docs/PHASE1_GUIDE.md and check licenses in
	docs/MODEL_AND_DATA_LICENSES.md BEFORE any use beyond research.
"""
from __future__ import annotations
import argparse
import hashlib
import sys
import urllib.request
import zipfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.core.config import AppConfig  # noqa: E402
def download(url: str, dst: Path) -> None:
	print(f"downloading {url}")
	def hook(n, bs, total):
		if total > 0:
			print(f"\r  {min(100.0, n * bs * 100.0 / total):5.1f}% ({n * bs / 1e6:.1f}/{total / 1e6:.1f} MB)", end="")
	urllib.request.urlretrieve(url, dst, reporthook=hook)
	print()
def sha256(path: Path) -> str:
	h = hashlib.sha256()
	with open(path, "rb") as f:
		for chunk in iter(lambda: f.read(1 << 20), b""):
			h.update(chunk)
	return h.hexdigest()
def main() -> None:
	ap = argparse.ArgumentParser()
	ap.add_argument("--package", action="append", help="buffalo_l / antelopev2 (repeatable)")
	args = ap.parse_args()
	cfg = AppConfig()
	packages = args.package or list(cfg.get("insightface_packages", {}).keys())
	root = cfg.insightface_root
	root.mkdir(parents=True, exist_ok=True)
	
	for pkg in packages:
		meta = cfg.get("insightface_packages", {})[pkg]
		zpath = root / f"{pkg}.zip"
		if not zpath.exists():
			download(meta["url"], zpath)
		digest = sha256(zpath)
		print(f"  sha256: {digest}")
		expected = meta.get("sha256") or ""
		if expected and digest != expected:
			raise SystemExit(f"sha256 mismatch for {pkg}: expected {expected}")
		target = root / pkg
		if not (target / meta["det_model"]).exists():
			with zipfile.ZipFile(zpath) as z:
				z.extractall(target)
			for d in [p for p in target.iterdir() if p.is_dir()]:   # flatten nested archive dirs
				for f in d.iterdir():
					f.rename(target / f.name)
				d.rmdir()
		print(f"  installed {pkg}: {sorted(p.name for p in target.glob('*.onnx'))}")
	print("done. next: python scripts/check_environment.py")
if __name__ == "__main__":
	main()