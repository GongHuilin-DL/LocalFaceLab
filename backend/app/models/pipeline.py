"""End-to-end pipeline: detect -> align -> quality -> embed (order fixed).

兼容层：原版 `app.models.pipeline` 是独立模块，历史脚本/文档以
`from app.models.pipeline import FacePipeline` 方式引用。实现已收敛到
app.models.base.FacePipeline（同时兼容两种构造签名），此处仅保留导入路径，
避免重复实现造成行为漂移。
"""
from __future__ import annotations

from app.models.base import FacePipeline

__all__ = ["FacePipeline"]
