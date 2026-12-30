from __future__ import annotations

import logging

from app.database import repository

logger = logging.getLogger("facelab.models")


class ModelService:
    """管线清单 / 激活状态 / 索引一致性的查询与切换。"""

    def __init__(self, cfg, face_service, index_manager):
        self.cfg = cfg
        self.face = face_service
        self.indexes = index_manager

    # ---- 激活状态 ----
    def restore_active(self, session) -> None:
        """重启后恢复上次激活的管线（尽力而为）。"""
        name = repository.get_setting(session, "active_pipeline", None)
        if name and name != self.face.active_name:
            try:
                self.face.set_active(name)
            except Exception as e:
                logger.warning("could not restore active pipeline %s: %s", name, e)

    def set_active(self, session, pipeline: str) -> str:
        self.face.set_active(pipeline)  # 校验 + 构建（失败抛 ValueError）
        repository.set_setting(session, "active_pipeline", pipeline)
        repository.audit(session, "model.activate", entity_type="model", entity_id=pipeline)
        session.commit()
        return pipeline

    # ---- 查询 ----
    def _known_ids(self, session) -> list[str]:
        """configs/models.yaml 声明的管线 ∪ 库中已有特征的模型 id。"""
        specs = self.cfg.get("pipelines", {}) or {}
        return sorted(set(specs) | set(repository.model_ids(session)))

    def list_models(self, session) -> list[dict]:
        out = []
        active = self.face.active_name
        for name in self._known_ids(session):
            spec = (self.cfg.get("pipelines", {}) or {}).get(name, {})
            emb = repository.count_embeddings(session, name)
            icount = self.indexes.count(name)
            out.append({"id": name, "detector": spec.get("detector"),
                        "embedder": spec.get("embedder"), "active": name == active,
                        "embeddings": emb, "index_count": icount,
                        "consistent": (emb == icount) if (emb or icount) else None})
        return out

    def info(self, session, model_id: str) -> dict:
        """单管线详情（/models/active 用）。不依赖 registry 内部属性：
        激活管线取运行对象；未激活的用 models.yaml 声明兜底。"""
        if model_id not in self._known_ids(session):
            raise LookupError(f"unknown pipeline: {model_id}")
        spec = (self.cfg.get("pipelines", {}) or {}).get(model_id, {})
        detector, embedder = spec.get("detector"), spec.get("embedder")
        if model_id == self.face.active_name:
            try:
                pipe = self.face.active_pipeline_obj()
                detector = pipe.detector.model_id
                embedder = pipe.embedder.model_id
            except Exception as e:
                logger.warning("info: active pipeline object unavailable: %s", e)
        n = repository.count_embeddings(session, model_id)
        try:
            ready = self.indexes.ready(model_id)
            consistent = self.indexes.consistent(model_id, n)
        except Exception:
            ready, consistent = None, None
        return {"id": model_id, "pipeline": model_id, "detector": detector,
                "embedder": embedder, "active": model_id == self.face.active_name,
                "embeddings": n, "index_count": self.indexes.count(model_id),
                "index_ready": ready, "consistent": consistent}
