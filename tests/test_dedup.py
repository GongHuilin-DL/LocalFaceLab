"""视频抽帧近重复人脸抑制（is_duplicate）单元测试。

纯离线测试：只依赖 numpy。
"""
import numpy as np

from app.vision.dedup import is_duplicate


def _unit(seed, dim=16):
    v = np.random.default_rng(seed).normal(size=dim)
    return (v / np.linalg.norm(v)).astype(np.float32)


def test_empty_accepted_is_not_duplicate():
    assert is_duplicate(_unit(0), [], 0.85) is False


def test_zero_norm_vector_is_not_duplicate():
    v = np.zeros(16, dtype=np.float32)
    assert is_duplicate(v, [_unit(1)], 0.85) is False


def test_identical_vector_is_duplicate():
    v = _unit(1)
    assert is_duplicate(v, [v], 0.85) is True


def test_orthogonal_vector_is_not_duplicate():
    a = _unit(2)
    b = _unit(3)
    b = b - float(b @ a) * a                      # Gram-Schmidt：去掉与 a 平行的分量
    b = (b / np.linalg.norm(b)).astype(np.float32)
    assert is_duplicate(b, [a], 0.85) is False


def test_threshold_is_respected():
    a = _unit(4)
    rng = np.random.default_rng(9)
    o = rng.normal(size=16)
    o = o - float(o @ a) * a
    o = o / np.linalg.norm(o)
    # 构造 cos(b, a) = 0.90 的向量
    b = 0.90 * a + np.sqrt(1 - 0.90 ** 2) * o
    b = (b / np.linalg.norm(b)).astype(np.float32)
    assert is_duplicate(b, [a], 0.85) is True     # 0.90 >= 0.85 → 重复
    assert is_duplicate(b, [a], 0.95) is False    # 0.90 <  0.95 → 不重复
