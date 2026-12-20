"""AppConfig.resolve 占位符解析守卫。"""
from pathlib import Path

import pytest

from app.core.config import AppConfig


def test_resolve_placeholders():
    cfg = AppConfig()
    p = cfg.resolve("{models_dir}/magface/magface_r100.pth")
    assert p.is_absolute()
    assert str(cfg.models_dir) in str(p)
    assert p.name == "magface_r100.pth"

    p2 = cfg.resolve("{data_dir}/indexes/x.faiss")
    assert str(cfg.data_dir) in str(p2)

    p3 = cfg.resolve("plain/path.onnx")          # 无占位符 → 原样返回
    assert str(p3) == str(Path("plain/path.onnx"))


def test_resolve_unknown_placeholder_raises():
    cfg = AppConfig()
    with pytest.raises(ValueError):
        cfg.resolve("{no_such_dir}/x.onnx")
