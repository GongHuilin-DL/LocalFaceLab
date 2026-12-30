"""人脸聚类服务（v0.5）。

入口：
- cluster_video(video_id | sample_ids)：对一次视频导入产生的 pending 样本聚类。
- cluster_global(identity_ids?)：全库 active 样本聚类核查。

设计原则：
- 聚类只产出建议（纯内存 proposal），绝不直接改库；
- 执行只发生在显式 commit；逐动作事务，单动作失败不影响其余。

算法：凝聚层次聚类（average linkage + 余弦距离阈值）。
  similarity_threshold=0.55 表示"两两余弦相似度 >= 0.55 归为同簇"；
  sklearn 缺失时自动降级为贪心 leader 聚类（语义一致，质量略低）。
"""
from __future__ import annotations

import logging
from typing import Callable

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import AppConfig
from app.database import repository
from app.database.models import FaceEmbedding, FaceSample, Identity, gen_id

logger = logging.getLogger("facelab.cluster")

MAX_SAMPLES = 2000        # 单次聚类样本上限（防呆）
MAX_REEXTRACT = 500       # 单次 reextract 样本上限
THUMB_PER_GROUP = 8       # 每组返回的预览样本数

try:
    from sklearn.cluster import AgglomerativeClustering
    _HAVE_SKLEARN = True
except Exception:  # noqa: BLE001  ImportError 或版本不兼容
    _HAVE_SKLEARN = False


def _cohesion(vectors: np.ndarray) -> float:
    """组内平均两两余弦相似度（单成员组 = 1.0）。"""
    if vectors.shape[0] < 2:
        return 1.0
    n = vectors / (np.linalg.norm(vectors, axis=1, keepdims=True) + 1e-8)
    sims = n @ n.T
    iu = np.triu_indices(vectors.shape[0], k=1)
    return float(sims[iu].mean())


def cluster_vectors(vectors: np.ndarray, sim_threshold: float = 0.55,
                    min_size: int = 2) -> np.ndarray:
    """向量 → 组标签数组（-1 = 未分组/噪声）。纯函数，便于测试。"""
    if vectors.shape[0] == 0:
        return np.zeros((0,), dtype=int)
    dist_threshold = float(min(max(1.0 - float(sim_threshold), 0.0), 1.0))
    labels = None
    if _HAVE_SKLEARN:
        try:
            import inspect
            params = inspect.signature(AgglomerativeClustering.__init__).parameters
            metric_kw = "metric" if "metric" in params else "affinity"
            model = AgglomerativeClustering(
                n_clusters=None,
                distance_threshold=dist_threshold,
                linkage="average",
                compute_full_tree=True,
                **{metric_kw: "cosine"},
            )
            labels = model.fit_predict(vectors).astype(int)
        except Exception as e:  # noqa: BLE001
            logger.warning("AgglomerativeClustering 失败，降级为贪心聚类: %s", e)
            labels = None
    if labels is None:
        labels = _greedy_cluster(vectors, dist_threshold)
    labels = labels.astype(int)
    if int(min_size) > 1:
        for lbl in np.unique(labels):
            idx = np.where(labels == lbl)[0]
            if idx.size < int(min_size):
                labels[idx] = -1
    return labels


def _greedy_cluster(vectors: np.ndarray, dist_threshold: float) -> np.ndarray:
    """降级实现：贪心 leader 聚类。"""
    n = vectors / (np.linalg.norm(vectors, axis=1, keepdims=True) + 1e-8)
    centers: list[np.ndarray] = []
    labels = np.zeros((n.shape[0],), dtype=int)
    for i in range(n.shape[0]):
        best, best_sim = -1, -1.0
        for ci, c in enumerate(centers):
            s = float(n[i] @ c)
            if s > best_sim:
                best, best_sim = ci, s
        if best >= 0 and (1.0 - best_sim) <= dist_threshold:
            labels[i] = best
            merged = centers[best] * 0.8 + n[i] * 0.2
            centers[best] = merged / (np.linalg.norm(merged) + 1e-8)
        else:
            centers.append(n[i].copy())
            labels[i] = len(centers) - 1
    return labels


class ClusterService:
    """聚类建议 + 确认执行。聚类不需要模型；仅 reextract 需要。"""

    def __init__(self, cfg: AppConfig, faces, identities, indexes,
                 pipeline_resolver: Callable | None = None):
        self.cfg = cfg
        self.faces = faces            # FaceService（reextract 默认解析管线用；可为 None）
        self.identities = identities  # IdentityService（commit 执行用）
        self.indexes = indexes        # IndexManager（reextract 索引同步用）
        self._resolver = pipeline_resolver

    # ---------- 内部工具 ----------

    def _resolve_model_id(self, session: Session, model_id: str | None) -> str:
        """特征命名空间的唯一来源 = 管线名（FaceService.active_name）。

        原实现返回 pipe.embedder.model_id（如 arcface_r50_buffalo_l），
        而入库路径写入的是管线名（如 buffalo_l），导致聚类默认取不到任何特征。
        """
        if model_id:
            return model_id
        name = getattr(self.faces, "active_name", None)
        if name:
            return name
        pipe = self.faces.active_pipeline_obj()
        return getattr(pipe, "model_id", None) or pipe.embedder.model_id

    def _video_sample_ids(self, session: Session, video_id, sample_ids) -> list[str]:
        if sample_ids:
            return list(dict.fromkeys(sample_ids))   # 去重保序（优先于 video_id）
        if sample_ids == [] and not video_id:
            return []                                # 显式空批 = 空跑（smoke 契约：200 + 空 groups）
        if not video_id:
            raise ValueError("需要提供 video_id 或 sample_ids 之一")
        # 语义对齐：pending = identity_id IS NULL（模型无 status 列）。
        # 注意：ingest 落库的 source_ref 是时间戳（"3.20s"）而非 video_id，
        # 故按 video_id 检索通常为空——前端始终传 sample_ids，此分支仅兼容测试/外部调用。
        rows = session.scalars(
            select(FaceSample)
            .where(FaceSample.identity_id.is_(None),
                   FaceSample.source_type == "video",
                   FaceSample.source_ref == str(video_id))
            .order_by(FaceSample.created_at)
        ).all()
        ids = [r.id for r in rows]
        if not ids:
            raise ValueError("按 video_id 未找到 pending 样本；"
                             "请改传 sample_ids（前端持有本次导入的 pending 列表）")
        return ids


    def _collect(self, session: Session, sample_ids: list[str], model_id: str):
        if not sample_ids:
            raise ValueError("没有可聚类的样本")
        if len(sample_ids) > MAX_SAMPLES:
            raise ValueError(f"样本数 {len(sample_ids)} 超过单次聚类上限 {MAX_SAMPLES}；"
                             "请缩小范围（identity_ids / 分批）")
        rows = session.execute(
            select(FaceEmbedding.sample_id, FaceEmbedding.vector)
            .where(FaceEmbedding.model_id == model_id,
                   FaceEmbedding.sample_id.in_(sample_ids))
        ).all()
        have = {r[0]: np.frombuffer(r[1], dtype=np.float32) for r in rows}
        ordered = [s for s in sample_ids if s in have]
        missing = [s for s in sample_ids if s not in have]
        if not ordered:
            dist = dict(session.execute(
                select(FaceEmbedding.model_id, func.count())
                .where(FaceEmbedding.sample_id.in_(sample_ids))
                .group_by(FaceEmbedding.model_id)).all())
            if dist:
                hint = "；这些样本现有特征分布：" + \
                       "、".join(f"{k}×{v}" for k, v in sorted(dist.items()))
            else:
                hint = "；且这些样本在任何模型下都没有特征（从未成功提取或已被清理）"
            raise ValueError(f"样本在模型 {model_id} 下均无特征（可用 /admin/reextract 补齐）{hint}")
            # raise ValueError(f"样本在模型 {model_id} 下均无特征（可用 /admin/reextract 补齐）")
        dims = {int(have[s].shape[0]) for s in ordered}
        if len(dims) > 1:
            raise ValueError(f"特征维度不一致: {sorted(dims)} —— 数据异常，请检查")
        vecs = np.stack([have[s] for s in ordered], axis=0)
        return ordered, vecs, missing

    def _sample_infos(self, session: Session, ids: list[str]) -> dict:
        rows = session.scalars(select(FaceSample).where(FaceSample.id.in_(ids))).all()
        return {r.id: {
            "sample_id": r.id,
            "identity_id": r.identity_id,
            "status": "pending" if r.identity_id is None else "active",
            "det_score": round(float(r.det_score or 0.0), 4),
            "quality_score": round(float(r.quality_score or 0.0), 4),
            "source_type": r.source_type,
            "source_ref": r.source_ref,
        } for r in rows}


    def _pack(self, ordered, labels, vecs, infos):
        groups, noise_ids = [], []
        noise = {"label": -1, "size": 0, "sample_ids": [], "preview": [], "samples": []}
        for lbl in sorted(set(int(x) for x in labels.tolist())):
            idx = [i for i, l in enumerate(labels) if int(l) == lbl]
            sids = [ordered[i] for i in idx]
            entry = {
                "label": lbl,
                "size": len(sids),
                "cohesion": round(_cohesion(vecs[idx]), 4),
                "sample_ids": sids,
                "preview": sids[:THUMB_PER_GROUP],
                "samples": [infos[s] for s in sids[:THUMB_PER_GROUP]],
            }
            if lbl < 0:
                noise_ids = sids
                noise = entry
            else:
                groups.append(entry)
        groups.sort(key=lambda g: -g["size"])
        return groups, noise

    # ---------- 视频批次聚类 ----------

    def cluster_video(self, session: Session, video_id=None, sample_ids=None,
                      sim_threshold: float = 0.55, min_size: int = 2,
                      model_id: str | None = None) -> dict:
        ids = self._video_sample_ids(session, video_id, sample_ids)
        mid = self._resolve_model_id(session, model_id)
        if not ids:
            return {"scope": "video", "video_id": video_id, "model_id": mid,
                    "params": {"similarity_threshold": float(sim_threshold),
                               "min_cluster_size": int(min_size)},
                    "stats": {"n_samples": 0, "n_clusters": 0, "n_noise": 0,
                              "n_missing": 0},
                    "missing": [], "groups": [],
                    "noise": {"label": -1, "size": 0, "sample_ids": [],
                              "preview": [], "samples": []}}
        ordered, vecs, missing = self._collect(session, ids, mid)
        labels = cluster_vectors(vecs, sim_threshold, min_size)
        infos = self._sample_infos(session, ordered)
        groups, noise = self._pack(ordered, labels, vecs, infos)
        return {
            "scope": "video",
            "video_id": video_id,
            "model_id": mid,
            "params": {"similarity_threshold": float(sim_threshold),
                       "min_cluster_size": int(min_size)},
            "stats": {"n_samples": len(ordered), "n_clusters": len(groups),
                      "n_noise": noise["size"], "n_missing": len(missing)},
            "missing": missing,
            "groups": groups,
            "noise": noise,
        }

    def commit_video(self, session: Session, groups: list[dict]) -> list[dict]:
        results = []
        for idx, g in enumerate(groups or []):
            try:
                action = (g.get("action") or "").lower()
                sids = list(g.get("sample_ids") or [])
                if action == "create":
                    ident = self.identities.create_identity(
                        session, (g.get("display_name") or "").strip() or f"视频人物-{idx + 1}")
                    for sid in sids:
                        self.identities.assign_sample(session, sid, ident.id)
                    results.append({"index": idx, "ok": True, "action": "create",
                                    "identity_id": ident.id, "count": len(sids)})
                elif action == "assign":
                    iid = g.get("identity_id")
                    if not iid:
                        raise ValueError("assign 需要 identity_id")
                    for sid in sids:
                        self.identities.assign_sample(session, sid, iid)
                    results.append({"index": idx, "ok": True, "action": "assign",
                                    "identity_id": iid, "count": len(sids)})
                elif action == "discard":
                    if not sids:
                        raise ValueError("discard 需要 sample_ids")
                    for sid in sids:
                        self.identities.delete_sample(session, sid)
                    results.append({"index": idx, "ok": True, "action": "discard",
                                    "count": len(sids)})
                elif action == "keep":
                    results.append({"index": idx, "ok": True, "action": "keep"})
                else:
                    raise ValueError(f"unknown action: {action!r}")
            except Exception as e:  # noqa: BLE001
                logger.exception("video cluster commit group %s failed", idx)
                results.append({"index": idx, "ok": False, "error": str(e)[:300]})
        return results

    # ---------- 全库聚类核查 ----------

    def cluster_global(self, session: Session, sim_threshold: float = 0.55,
                       min_size: int = 2, identity_ids=None,
                       model_id: str | None = None) -> dict:
        # q = select(FaceSample).where(FaceSample.status == "active")
        q = select(FaceSample).where(FaceSample.identity_id.isnot(None))   # active = 已分配身份
        if identity_ids:
            q = q.where(FaceSample.identity_id.in_(list(identity_ids)))
        rows = session.scalars(q.order_by(FaceSample.created_at)).all()
        ids = [r.id for r in rows]
        if not ids:
            raise ValueError("库中没有 active 样本（或指定身份下没有样本）")
        mid = self._resolve_model_id(session, model_id)
        ordered, vecs, missing = self._collect(session, ids, mid)
        labels = cluster_vectors(vecs, sim_threshold, min_size)
        infos = self._sample_infos(session, ordered)
        groups, noise = self._pack(ordered, labels, vecs, infos)

        involved = {v["identity_id"] for v in infos.values() if v["identity_id"]}
        names = {}
        if involved:
            for r in session.scalars(
                    select(Identity).where(Identity.id.in_(involved))).all():
                names[r.id] = r.display_name

        for g in groups:
            breakdown = {}
            for sid in g["sample_ids"]:
                iid = infos[sid]["identity_id"]
                if iid:
                    breakdown[iid] = breakdown.get(iid, 0) + 1
            parts = [{"identity_id": iid, "display_name": names.get(iid, "(已删除)"),
                      "count": c}
                     for iid, c in sorted(breakdown.items(), key=lambda kv: -kv[1])]
            g["identity_breakdown"] = parts
            g["conflict"] = len(parts) >= 2

        suggestions, split_hints = self._suggest(groups, infos, names)
        return {
            "scope": "global",
            "model_id": mid,
            "params": {"similarity_threshold": float(sim_threshold),
                       "min_cluster_size": int(min_size)},
            "stats": {"n_samples": len(ordered), "n_clusters": len(groups),
                      "n_noise": noise["size"], "n_missing": len(missing)},
            "missing": missing,
            "groups": groups,
            "noise": noise,
            "suggestions": suggestions,
            "split_hints": split_hints,
        }

    def _suggest(self, groups, infos, names):
        best_merge: dict[str, tuple] = {}   # src_identity_id -> (score, dst_id, reason)
        for g in groups:
            parts = g.get("identity_breakdown") or []
            if len(parts) < 2:
                continue
            dst = parts[0]                  # 样本最多的身份为主身份
            for p in parts[1:]:
                src = p["identity_id"]
                reason = (f"组{g['label']}: “{p['display_name']}”的 {p['count']} 张脸与"
                          f"“{dst['display_name']}”聚类在一起（组内相似度 {g['cohesion']}）")
                cand = (g["cohesion"], dst["identity_id"], reason)
                if src not in best_merge or cand[0] > best_merge[src][0]:
                    best_merge[src] = cand   # 每身份至多一条 src 建议，避免链式矛盾
        suggestions = [
            {"kind": "merge", "src_identity_id": src, "dst_identity_id": dst,
             "score": round(score, 4), "reason": reason}
            for src, (score, dst, reason) in best_merge.items()
        ]
        suggestions.sort(key=lambda s: -s["score"])

        scatter: dict[str, set] = {}
        for g in groups:
            for sid in g["sample_ids"]:
                iid = infos[sid]["identity_id"]
                if iid:
                    scatter.setdefault(iid, set()).add(g["label"])
        split_hints = [
            {"identity_id": iid, "display_name": names.get(iid, "(已删除)"),
             "group_labels": sorted(lbls)}
            for iid, lbls in scatter.items() if len(lbls) > 1
        ]
        return suggestions, split_hints

    def commit_global(self, session: Session, actions: list[dict]) -> list[dict]:
        results = []
        for idx, a in enumerate(actions or []):
            try:
                detail = self._exec_global_action(session, a or {})
                results.append({"index": idx, "ok": True, **detail})
            except Exception as e:  # noqa: BLE001
                logger.exception("global cluster commit action %s failed", idx)
                results.append({"index": idx, "ok": False, "error": str(e)[:300]})
        return results

    def _exec_global_action(self, session: Session, a: dict) -> dict:
        kind = (a.get("action") or "").lower()
        if kind == "merge":
            dst, src = a.get("dst_identity_id"), a.get("src_identity_id")
            if not dst or not src:
                raise ValueError("merge 需要 dst_identity_id 与 src_identity_id")
            r = self.identities.merge_identities(session, dst, src)
            return {"action": "merge", "dst_identity_id": dst, "src_identity_id": src,
                    "moved_samples": r.get("moved_samples")}
        if kind == "move":
            sids = list(a.get("sample_ids") or [])
            iid = a.get("identity_id")
            if not iid or not sids:
                raise ValueError("move 需要 identity_id 与 sample_ids")
            for sid in sids:
                self.identities.assign_sample(session, sid, iid)
            return {"action": "move", "identity_id": iid, "count": len(sids)}
        if kind == "create":
            sids = list(a.get("sample_ids") or [])
            if not sids:
                raise ValueError("create 需要 sample_ids")
            ident = self.identities.create_identity(
                session, (a.get("display_name") or "").strip() or "未命名身份")
            for sid in sids:
                self.identities.assign_sample(session, sid, ident.id)
            return {"action": "create", "identity_id": ident.id,
                    "display_name": ident.display_name, "count": len(sids)}
        if kind == "discard":
            sids = list(a.get("sample_ids") or [])
            if not sids:
                raise ValueError("discard 需要 sample_ids")
            for sid in sids:
                self.identities.delete_sample(session, sid)
            return {"action": "discard", "count": len(sids)}
        raise ValueError(f"unknown action: {kind!r}")

    def _next_index_key(self, session: Session, mid: str):
        """index_key 分配：仓库层若有实现则用之；否则按该模型内 max+1 兜底。
        待与 identity_service 的分配器收敛为单一来源（下一轮对齐）。"""
        if hasattr(repository, "next_index_key"):
            return repository.next_index_key(session)
        mx = session.scalar(select(func.max(FaceEmbedding.index_key))
                            .where(FaceEmbedding.model_id == mid))
        return (int(mx) if mx is not None else 0) + 1

    # ---------- 跨模型特征迁移（换嵌入模型不用重新录图） ----------

    def reextract(self, session: Session, pipeline_name: str,
                  identity_ids=None, overwrite: bool = False,
                  limit: int = MAX_REEXTRACT, pipe=None) -> dict:
        """对已有 active 样本，用指定管线的 embedder 补齐/重提特征（upsert）。

        核心约定：**特征的 model_id = 管线名**（与 FaceService.active_name、
        IdentityService._store_face 一致）。识别/比对/聚类都按管线名查 FAISS，
        若写成 embedder.model_id，迁移结果会落进一个永远查不到的命名空间。

        索引同步：新特征批量 add；覆盖已有特征时旧 key 先 remove 再以同 key
        add（FAISS IndexIDMap2 对重复 id 不会覆盖，只会追加）。同步失败显式
        回传 index_error，避免"DB 已写、索引没写、接口却报成功"。
        """
        if pipe is None:
            if self._resolver is not None:
                pipe = self._resolver(pipeline_name)
            elif getattr(self.faces, "registry", None) is not None:
                pipe = self.faces.registry.build_pipeline(pipeline_name)   # 未知管线 → ValueError → 400
            else:
                raise ValueError(f"unknown pipeline: {pipeline_name}（无可用管线解析器）")
        emb = pipe.embedder
        mid = pipeline_name
        embedder_id = getattr(emb, "model_id", None)

        q = select(FaceSample).where(FaceSample.identity_id.isnot(None))
        if identity_ids:
            q = q.where(FaceSample.identity_id.in_(list(identity_ids)))
        rows = session.scalars(q.order_by(FaceSample.created_at)).all()

        # 历史数据兼容：旧版 reextract 把特征写在 embedder_id 命名空间，
        # 这里把它们重挂到管线名，避免"迁移过却依然 index_empty"的僵尸数据。
        rehomed = self._rehome_legacy_embeddings(session, embedder_id, mid)
        rehomed_keys, rehomed_vecs = rehomed["keys"], rehomed["vecs"]

        existing = {r[0] for r in session.execute(
            select(FaceEmbedding.sample_id)
            .where(FaceEmbedding.model_id == mid)).all()}
        todo = [s for s in rows if overwrite or s.id not in existing]
        if len(todo) > int(limit):
            raise ValueError(f"待迁移样本 {len(todo)} 个，超过单次上限 {limit}；"
                             "请用 identity_ids 分批执行（已完成部分无需重复）")

        processed, skipped_have, skipped_nofile, failed = [], 0, 0, []
        add_keys, add_vecs, del_keys = [], [], []
        add_keys.extend(rehomed_keys)
        add_vecs.extend(rehomed_vecs)

        for s in rows:
            try:
                if s.id in existing and not overwrite:
                    skipped_have += 1
                    continue
                img = self._read_aligned_image(s)
                if img is None:
                    skipped_nofile += 1
                    continue
                vec = np.asarray(emb.extract_aligned(img), dtype=np.float32).reshape(-1)
                nrm = float(np.linalg.norm(vec))
                if nrm < 1e-6 or not np.isfinite(nrm):
                    raise ValueError("无效特征向量")
                vec = (vec / nrm).astype(np.float32)
                row = session.scalar(select(FaceEmbedding).where(
                    FaceEmbedding.sample_id == s.id,
                    FaceEmbedding.model_id == mid))
                if row is None:
                    key = repository.next_index_key(session)
                    session.add(FaceEmbedding(id=gen_id(), sample_id=s.id, model_id=mid,
                                              dim=int(vec.shape[0]), index_key=key,
                                              vector=vec.tobytes()))
                else:
                    if row.index_key is None:
                        row.index_key = repository.next_index_key(session)
                    else:
                        del_keys.append(int(row.index_key))
                    key = int(row.index_key)
                    row.vector = vec.tobytes()
                    row.dim = int(vec.shape[0])
                add_keys.append(key)
                add_vecs.append(vec)
                session.commit()
                processed.append(s.id)
            except Exception as e:  # noqa: BLE001  单样本失败不阻断整批
                session.rollback()
                failed.append({"sample_id": s.id, "error": str(e)[:200]})

        index_error = None
        try:
            if rehomed["removed_keys"]:
                self.indexes.remove(rehomed["legacy_id"],
                                    np.asarray(rehomed["removed_keys"], dtype="int64"))
                if self.indexes.count(rehomed["legacy_id"]) == 0:
                    self.indexes.drop(rehomed["legacy_id"])
            if del_keys:
                self.indexes.remove(mid, np.asarray(del_keys, dtype="int64"))
            if add_keys:
                self.indexes.add(mid, np.asarray(add_keys, dtype="int64"),
                                 np.stack(add_vecs))
            self.indexes.save(mid)
        except Exception as e:  # noqa: BLE001
            index_error = f"{type(e).__name__}: {e}"
            logger.error("reextract: 索引同步失败（可用 /admin/reindex 重建修复）: %s", e)

        return {
            "model_id": mid, "pipeline": pipeline_name,
            "embedder_id": embedder_id,
            "processed": len(processed), "sample_ids": processed,
            "skipped_have": skipped_have, "skipped_nofile": skipped_nofile,
            "rehomed": len(rehomed_keys),
            "failed": failed,
            "index_synced": index_error is None, "index_error": index_error,
        }

    def _rehome_legacy_embeddings(self, session: Session, legacy_id: str | None,
                                  mid: str) -> dict:
        """把旧版按 embedder_id 存的特征行重挂到管线名（保留 index_key）。

        仅当 legacy_id 不是另一个已注册管线名时才处理，避免误伤合法命名空间。
        """
        empty = {"keys": [], "vecs": [], "legacy_id": legacy_id, "removed_keys": []}
        if not legacy_id or legacy_id == mid:
            return empty
        if legacy_id in (self.cfg.get("pipelines") or {}):
            return empty
        rows = session.scalars(select(FaceEmbedding).where(
            FaceEmbedding.model_id == legacy_id)).all()
        if not rows:
            return empty
        current = {r[0] for r in session.execute(
            select(FaceEmbedding.sample_id).where(FaceEmbedding.model_id == mid)).all()}
        keys, vecs, removed_keys = [], [], []
        for e in rows:
            vec = np.frombuffer(e.vector, dtype=np.float32)
            if e.index_key is not None:
                removed_keys.append(int(e.index_key))
            if e.sample_id in current:
                session.delete(e)                 # 目标命名空间已有 → 丢弃重复行
            else:
                e.model_id = mid                  # 保留 index_key / vector，避免重新分配
                if e.index_key is not None:
                    keys.append(int(e.index_key))
                    vecs.append(vec.astype(np.float32))
        # 独立落盘：后续逐样本失败会 rollback，不应把重挂结果一起回滚
        # （否则索引同步阶段会拿着已回滚的 key 写入，产生"索引有、DB 无"）。
        session.commit()
        logger.info("reextract: 重挂 %d 条历史特征 %s -> %s", len(rows), legacy_id, mid)
        return {"keys": keys, "vecs": vecs, "legacy_id": legacy_id,
                "removed_keys": removed_keys}

    def _read_aligned_image(self, s):
        """定位样本的对齐图。

        DB 是数据源：aligned_path 是相对 data_dir 的精确路径，且真实布局为
        samples/<identity_id>/<sid>.aligned.jpg、待分配样本在 samples/_pending/。
        原实现只在 samples_dir 顶层 glob(f"{s.id}*")，永远匹配不到子目录文件，
        导致所有样本被计为 skipped_nofile，迁移实际 0 处理。
        """
        import cv2
        root = self.cfg.data_dir.resolve()
        rel = getattr(s, "aligned_path", None)
        if rel:
            p = (self.cfg.data_dir / rel).resolve()
            if p.is_relative_to(root) and p.exists():
                img = cv2.imread(str(p))
                if img is not None:
                    return img
        # 兼容历史/外部导入的目录布局，保留启发式兜底
        d = self.cfg.samples_dir
        if not d.exists():
            return None
        cands = sorted(d.glob(f"{s.id}*")) + sorted(d.glob(f"*/{s.id}*"))
        if not cands:
            return None
        aligned = [p for p in cands if "aligned" in p.stem.lower()]
        if aligned:
            return cv2.imread(str(aligned[0]))
        for p in cands:
            img = cv2.imread(str(p))
            if img is not None and min(img.shape[:2]) <= 160:
                return img
        return None
