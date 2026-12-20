"""1:N identity-level search with multi-template aggregation and open-set decision (doc §13.1/§13.2)."""
from __future__ import annotations

import numpy as np

from app.database import repository


class SearchEngine:
    def __init__(self, cfg, index_manager: "IndexManager"):
        self.cfg = cfg
        self.indexes = index_manager

    @staticmethod
    def _agg(scores, mode: str, topk: int) -> float:
        arr = np.asarray(scores, dtype=np.float64)
        if mode == "mean":
            return float(arr.mean())
        if mode == "topk_mean":
            kk = max(1, min(topk, arr.size))
            return float(np.sort(arr)[::-1][:kk].mean())
        return float(arr.max())  # "max"

    def search(self, session, model_id: str, query_vec, *, top_k: int | None = None,
               aggregation: str | None = None) -> dict:
        s = self.cfg.search
        top_k = int(top_k or s.top_k)
        aggregation = aggregation or s.aggregation
        total = self.indexes.count(model_id)
        if total == 0:
            return {"decision": "index_empty", "candidates": [], "total": 0, "aggregation": aggregation}

        # fetch more raw hits than identities so per-identity aggregation keeps enough signal
        k_raw = min(total, max(top_k * s.k_raw_multiplier, 200))
        scores, keys = self.indexes.search(model_id, np.asarray(query_vec, np.float32), k_raw)
        rows = repository.embedding_rows_by_keys(session, model_id, keys)

        groups: dict[str, list[tuple[float, str, str]]] = {}
        for sc, key in zip(scores, keys):
            r = rows.get(int(key))
            if not r or r["identity_id"] is None:  # pending samples never match
                continue
            groups.setdefault(r["identity_id"], []).append((float(sc), r["sample_id"], r["display_name"]))

        candidates = []
        for ident, items in groups.items():
            vals = [x[0] for x in items]
            score = self._agg(vals, aggregation, s.topk_mean_k)
            best = max(items, key=lambda x: x[0])
            candidates.append({"identity_id": ident, "display_name": best[2],
                               "score": score, "sample_id": best[1]})
        candidates.sort(key=lambda c: c["score"], reverse=True)
        candidates = candidates[:top_k]

        best = candidates[0]["score"] if candidates else -1.0
        if best >= s.match_threshold:
            decision = "matched"
        elif best >= s.candidate_threshold:
            decision = "ambiguous"
        else:
            decision = "no_match"
        return {"decision": decision, "candidates": candidates, "total": total, "aggregation": aggregation}
