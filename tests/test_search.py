import numpy as np
# import pytest
# pytest.importorskip("faiss", reason="FAISS 未安装，向量索引相关测试跳过")

from app.core.config import AppConfig

import pytest

pytest.importorskip("faiss", reason="FAISS 未安装，向量索引相关测试跳过")

from app.search.index_manager import IndexManager

@pytest.fixture
def cfg(tmp_path):
    c = AppConfig()
    c.indexes_dir = tmp_path / "idx"
    c.indexes_dir.mkdir(parents=True)
    return c


def _vecs(n, dim, seed):
    v = np.random.default_rng(seed).normal(size=(n, dim))
    return (v / np.linalg.norm(v, axis=1, keepdims=True)).astype(np.float32)


def test_add_search_remove_rebuild(cfg):
    im = IndexManager(cfg)
    vecs = _vecs(10, 8, 0)
    keys = np.arange(1, 11, dtype="int64")
    im.add("m", keys, vecs)
    assert im.count("m") == 10
    scores, ks = im.search("m", vecs[3], 5)
    assert ks[0] == 4
    assert abs(scores[0] - float(vecs[3] @ vecs[3])) < 1e-4
    im.remove("m", [4])
    assert im.count("m") == 9
    im2 = IndexManager(cfg)  # reload from disk
    assert im2.count("m") == 9
    keep = [k for k in keys if k != 4]
    im.rebuild("m", np.asarray(keep, "int64"), np.stack([vecs[k - 1] for k in keep]))
    scores, ks = im.search("m", vecs[3], 3)
    assert 4 not in ks


def test_dim_mismatch(cfg):
    im = IndexManager(cfg)
    im.add("m", np.array([1], dtype="int64"), _vecs(1, 8, 1))
    with pytest.raises(ValueError):
        im.search("m", np.zeros(4, np.float32), 1)
    with pytest.raises(ValueError):
        im.add("m", np.array([2], dtype="int64"), _vecs(1, 16, 2))
