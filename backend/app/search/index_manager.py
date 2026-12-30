"""Per-model FAISS IndexIDMap2(IndexFlatIP) over L2-normalized vectors.

- inner product on normalized vectors == cosine similarity
- index_key == FaceEmbedding.index_key (int64), so search results join back to DB
- every mutation persists to data/indexes/<model_id>.faiss
- exact search (Flat) is fine for prototype scale (<= ~1e5); switch to IVF/HNSW later
"""
from __future__ import annotations

import threading

# import faiss
try:
    import faiss
except ImportError as _e:  # pragma: no cover
    faiss = None
    _FAISS_IMPORT_ERROR = _e


def _require_faiss():
    if faiss is None:
        raise RuntimeError(
            "FAISS 未安装，向量检索不可用。请执行: pip install faiss-cpu "
            f"(原始导入错误: {_FAISS_IMPORT_ERROR})"
        )

import numpy as np


class IndexManager:
    def __init__(self, cfg):
        _require_faiss()
        self.cfg = cfg
        self._lock = threading.RLock()
        self._cache: dict[str, faiss.Index] = {}

    def _path(self, model_id: str):
        return self.cfg.indexes_dir / f"{model_id}.faiss"

    def _load(self, model_id: str):
        p = self._path(model_id)
        if p.exists():
            idx = faiss.read_index(str(p))
            self._cache[model_id] = idx
            return idx
        return None

    def _get(self, model_id: str, dim: int):
        idx = self._cache.get(model_id) or self._load(model_id)
        if idx is None:
            idx = faiss.IndexIDMap2(faiss.IndexFlatIP(dim))
            self._cache[model_id] = idx
        return idx

    def add(self, model_id: str, keys, vectors) -> None:
        keys = np.ascontiguousarray(keys, dtype="int64")
        vectors = np.ascontiguousarray(vectors, dtype="float32")
        with self._lock:
            idx = self._get(model_id, vectors.shape[1])
            if idx.d != vectors.shape[1]:
                raise ValueError(f"index dim {idx.d} != vector dim {vectors.shape[1]}; "
                                 f"rebuild the '{model_id}' index (POST /admin/reindex)")
            idx.add_with_ids(vectors, keys)
            self.save(model_id)

    def remove(self, model_id: str, keys) -> None:
        keys = np.ascontiguousarray(keys, dtype="int64")
        with self._lock:
            idx = self._cache.get(model_id) or self._load(model_id)
            if idx is not None:
                idx.remove_ids(keys)
                self.save(model_id)

    def search(self, model_id: str, vector, k: int):
        vec = np.ascontiguousarray(vector, dtype="float32")
        with self._lock:
            idx = self._cache.get(model_id) or self._load(model_id)
            if idx is None or idx.ntotal == 0:
                return [], []
            if idx.d != vec.shape[0]:
                raise ValueError(f"index dim {idx.d} != query dim {vec.shape[0]}; "
                                 f"rebuild the '{model_id}' index")
            k = int(min(k, idx.ntotal))
            if k <= 0:
                return [], []
            D, I = idx.search(vec[None, :], k)
            scores, keys = [], []
            for s, i in zip(D[0].tolist(), I[0].tolist()):
                if i >= 0:
                    scores.append(float(s))
                    keys.append(int(i))
            return scores, keys

    def count(self, model_id: str) -> int:
        with self._lock:
            idx = self._cache.get(model_id) or self._load(model_id)
            return int(idx.ntotal) if idx is not None else 0

    def rebuild(self, model_id: str, keys, vectors) -> None:
        keys = np.ascontiguousarray(keys, dtype="int64")
        vectors = np.ascontiguousarray(vectors, dtype="float32")
        with self._lock:
            idx = faiss.IndexIDMap2(faiss.IndexFlatIP(vectors.shape[1]))
            if len(keys):
                idx.add_with_ids(vectors, keys)
            self._cache[model_id] = idx
            self.save(model_id)

    def drop(self, model_id: str) -> None:
        with self._lock:
            self._cache.pop(model_id, None)
            p = self._path(model_id)
            if p.exists():
                p.unlink()

    def save(self, model_id: str) -> None:
        idx = self._cache.get(model_id)
        if idx is None:
            return
        self.cfg.indexes_dir.mkdir(parents=True, exist_ok=True)
        faiss.write_index(idx, str(self._path(model_id)))

    def reload(self) -> None:
        """Drop in-memory caches so indexes are re-read from disk (post-restore)."""
        with self._lock:
            self._cache.clear()

    def ready(self, model_id: str) -> bool:
        """索引是否已构建（磁盘文件存在且可加载）。供 ModelService.info 使用。"""
        with self._lock:
            try:
                return (self._cache.get(model_id) or self._load(model_id)) is not None
            except Exception:  # noqa: BLE001  损坏的 .faiss 视为未就绪
                return False

    def consistent(self, model_id: str, expected_count: int | None = None) -> bool:
        """索引条目数是否与数据库中的特征数一致。供 ModelService.info 使用。"""
        n = self.count(model_id)
        return n == int(expected_count) if expected_count is not None else n == 0
