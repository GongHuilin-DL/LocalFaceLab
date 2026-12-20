"""Near-duplicate suppression for frame-sampled faces (Phase 5 refinement)."""
from __future__ import annotations

import numpy as np


def is_duplicate(vec: np.ndarray, accepted: list[np.ndarray], threshold: float) -> bool:
    """True when vec is within `threshold` cosine of any already-accepted embedding."""
    if not accepted:
        return False
    v = np.asarray(vec, dtype=np.float32)
    n = float(np.linalg.norm(v))
    if n < 1e-8:
        return False
    A = np.stack([np.asarray(a, dtype=np.float32) for a in accepted])
    return bool(float((A @ (v / n)).max()) >= threshold)
