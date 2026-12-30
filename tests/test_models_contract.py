"""模型层（backend/app/models）与原版 models 目录的功能对齐守卫。

覆盖：原版导入路径与构造签名、几何代理与便利方法、注册表公开 API/device、
官方 insightface 后端的 provider 回退与两代 detect API、torch 官方仓库配置字段、
以及 benchmark 链路依赖的 pipeline.quality_kwargs。
全部用例不依赖真实权重、GPU 或 insightface/torch 安装包。
"""
from __future__ import annotations

import inspect
import sys
import types
from types import SimpleNamespace

import numpy as np
import pytest

from app.core.config import AppConfig
from app.models import (AnalyzedFace, BaseDetector, BaseEmbedder, ColorOrder,
                        DetectedFace, FaceDetector, FaceEmbedder, FacePipeline,
                        ModelRegistry)
from app.models import insightface_impl
from app.models.fake_impl import FakeDetector, FakeEmbedder


def _img(h=160, w=160):
    return np.random.randint(0, 255, (h, w, 3), dtype=np.uint8)


@pytest.fixture
def fake_zoo(monkeypatch):
    """注入假的 insightface.model_zoo / onnxruntime，返回调用记录。"""
    calls = []

    class Zoo:
        @staticmethod
        def get_model(path, providers=None):
            calls.append((str(path), list(providers or [])))
            if "CUDAExecutionProvider" in (providers or []):
                raise RuntimeError("CUDA failure: libcudart not found")
            return SimpleNamespace(session="fake-session")

    zoo_mod = types.ModuleType("insightface.model_zoo")
    zoo_mod.model_zoo = Zoo
    pkg = types.ModuleType("insightface")
    pkg.__path__ = []
    ort = types.ModuleType("onnxruntime")
    ort.get_available_providers = lambda: ["CUDAExecutionProvider", "CPUExecutionProvider"]
    monkeypatch.setitem(sys.modules, "insightface", pkg)
    monkeypatch.setitem(sys.modules, "insightface.model_zoo", zoo_mod)
    monkeypatch.setitem(sys.modules, "onnxruntime", ort)
    return calls


# ---- 1. 原版模块路径与构造签名 -------------------------------------------
def test_legacy_pipeline_module_and_constructor():
    from app.models.pipeline import FacePipeline as LegacyPipeline
    assert LegacyPipeline is FacePipeline
    p = LegacyPipeline(FakeDetector(), FakeEmbedder(), quality_kwargs={"det_score_min": 0.1})
    assert p.quality_kwargs == {"det_score_min": 0.1}
    assert p.align_size == 112
    faces = p.analyze(_img(), embed=True)
    assert faces and faces[0].embedding is not None
    assert 0.0 <= faces[0].quality.score <= 1.0
    assert abs(float(np.linalg.norm(faces[0].embedding)) - 1.0) < 1e-4
    # 单次覆盖（原版 analyze(..., quality_kwargs=...) 语义）
    assert p.analyze(_img(), embed=False, quality_kwargs={}) != []


def test_service_pipeline_constructor_keeps_namespace():
    p = FacePipeline("fake", FakeDetector(), FakeEmbedder(), AppConfig().quality)
    assert p.model_id == "fake"          # 管线名即特征命名空间
    assert isinstance(p.quality_kwargs, dict) and "sharpness_min" in p.quality_kwargs
    assert p.embedding_dim == 16


def test_geometry_passthrough_and_extract_helper():
    d = DetectedFace(np.array([10, 10, 60, 60], np.float32),
                     np.zeros((5, 2), np.float32), 0.9)
    assert d.width == 50 and d.height == 50
    af = AnalyzedFace(face=d, aligned=np.zeros((112, 112, 3), np.uint8),
                      quality=SimpleNamespace(), embedding=None)
    assert af.width == 50 and af.height == 50 and af.det_score == 0.9
    assert np.array_equal(af.bbox, d.bbox)
    # 原版 FaceEmbedder.extract：对齐后嵌入
    v = FakeEmbedder().extract(_img(), d)
    assert v.shape == (16,) and abs(float(np.linalg.norm(v)) - 1.0) < 1e-4
    assert FaceDetector is BaseDetector and FaceEmbedder is BaseEmbedder


# ---- 2. 注册表公开 API ---------------------------------------------------
def test_registry_public_builders_and_device():
    reg = ModelRegistry(AppConfig(), device="cpu")
    assert reg.device == "cpu"
    det = reg.build_detector("fake")
    emb = reg.build_embedder("fake")
    assert reg.build_detector("fake") is det       # 组件缓存
    assert reg.build_embedder("fake") is emb
    pipe = reg.build_pipeline("fake")
    assert pipe.detector is det and pipe.embedder is emb
    assert pipe.model_id == "fake"
    assert reg.build_pipeline("fake") is pipe
    assert reg.names == list(AppConfig().get("pipelines").keys())
    with pytest.raises(ValueError, match="unknown pipeline"):
        reg.build_pipeline("__nope__")


def test_registry_reports_missing_weights_with_actionable_hint():
    reg = ModelRegistry(AppConfig())
    with pytest.raises(ValueError, match="download_models.py"):
        reg.build_detector("scrfd_10gf_default")


# ---- 3. 官方 insightface 后端 --------------------------------------------
def test_ort_providers_and_cuda_fallback(fake_zoo, tmp_path, monkeypatch):
    assert insightface_impl.ort_providers(prefer_gpu=True) == [
        "CUDAExecutionProvider", "CPUExecutionProvider"]
    assert insightface_impl.ort_providers(prefer_gpu=False) == ["CPUExecutionProvider"]

    p = tmp_path / "m.onnx"
    p.write_bytes(b"onnx")
    obj = insightface_impl.get_model_with_fallback(
        p, providers=["CUDAExecutionProvider", "CPUExecutionProvider"])
    assert obj.session == "fake-session"
    assert fake_zoo[-1][1] == ["CPUExecutionProvider"]      # CUDA 失败后回退 CPU
    assert len(fake_zoo) == 2

    with pytest.raises(ValueError, match="模型权重缺失"):
        insightface_impl.get_model_with_fallback(tmp_path / "missing.onnx")


@pytest.mark.parametrize("new_api", [False, True])
def test_insightface_detector_signature_probe(fake_zoo, tmp_path, monkeypatch, new_api):
    bboxes = np.array([[10, 10, 50, 50, 0.7], [60, 60, 110, 110, 0.95]], np.float32)
    kpss = np.zeros((2, 5, 2), np.float32)

    class Model:
        input_size = None
        det_thresh = None
        session = "fake-session"

        def __init__(self):
            self.kwargs = None

        def prepare(self, ctx_id, **kw):
            self.kwargs = kw

    # 按"两代 API"构造不同的 detect 签名
    if new_api:
        class Model(Model):
            def detect(self, image, max_num=0, input_size=None, det_thresh=None):
                self.kwargs_seen = {"input_size": input_size, "det_thresh": det_thresh}
                return bboxes, kpss
    else:
        class Model(Model):
            def detect(self, image, max_num=0):
                self.kwargs_seen = {}
                return bboxes, kpss

    model = Model()
    monkeypatch.setattr(insightface_impl, "get_model_with_fallback",
                        lambda path, providers=None: model)
    p = tmp_path / "det.onnx"
    p.write_bytes(b"onnx")
    det = insightface_impl.InsightFaceDetector("scrfd", p, providers=["CPUExecutionProvider"])
    assert det.model_id == "scrfd" and det.det_size == (640, 640)
    faces = det.detect(_img())
    assert len(faces) == 2 and all(isinstance(f, DetectedFace) for f in faces)
    assert faces[0].det_score == pytest.approx(0.95)        # 按分数降序
    assert faces[0].bbox.shape == (4,) and faces[0].landmarks5.shape == (5, 2)
    assert ("input_size" in model.kwargs_seen) is new_api   # 签名探测正确


def test_insightface_embedder_native_get_feat(tmp_path, monkeypatch):
    class Rec:
        input_size = (112, 112)
        session = "fake-session"

        def prepare(self, ctx_id):
            pass

        def get_feat(self, imgs):
            assert len(imgs) == 1
            return np.arange(512, dtype=np.float32).reshape(1, 512) + 1

    monkeypatch.setattr(insightface_impl, "get_model_with_fallback",
                        lambda path, providers=None: Rec())
    p = tmp_path / "rec.onnx"
    p.write_bytes(b"onnx")
    emb = insightface_impl.InsightFaceEmbedder("arc", p)
    assert emb.color_order == ColorOrder.RGB and emb.embedding_dim == 512
    v = emb.extract_aligned(_img(112, 112))
    assert v.shape == (512,) and abs(float(np.linalg.norm(v)) - 1.0) < 1e-4

    with pytest.raises(ValueError, match="原生 get_feat"):
        insightface_impl.InsightFaceEmbedder("arc", p, mean=128.0)

    class Bad(Rec):
        def get_feat(self, imgs):
            return np.zeros((1, 512), np.float32)

    monkeypatch.setattr(insightface_impl, "get_model_with_fallback",
                        lambda path, providers=None: Bad())
    with pytest.raises(RuntimeError, match="invalid feature"):
        insightface_impl.InsightFaceEmbedder("arc", p).extract_aligned(_img(112, 112))


def test_insightface_constructors_keep_registry_signature():
    d = inspect.signature(insightface_impl.InsightFaceDetector.__init__)
    e = inspect.signature(insightface_impl.InsightFaceEmbedder.__init__)
    assert list(d.parameters)[1:3] == ["model_id", "onnx_path"]
    assert list(e.parameters)[1:3] == ["model_id", "onnx_path"]


# ---- 4. torch 官方仓库配置字段 -------------------------------------------
def test_registry_passes_torch_official_fields(tmp_path, monkeypatch):
    captured = {}

    class CapturingTorchEmbedder:
        model_id = "adaface"
        embedding_dim = 512

        def __init__(self, *args, **kwargs):
            captured["args"] = args
            captured.update(kwargs)

    import app.models.torch_impl as timpl
    monkeypatch.setattr(timpl, "TorchEmbedder", CapturingTorchEmbedder)
    cfg = AppConfig()
    cfg.root = tmp_path
    (tmp_path / "w.pth").write_bytes(b"weights")
    (tmp_path / "src").mkdir()
    cfg._models_cfg["embedders"] = {
        "t": {"kind": "torch", "framework": "adaface", "arch": "ir_101",
              "code_path": "src", "weights": "w.pth", "color_order": "bgr",
              "mean": 127.5, "std": 127.5}}
    reg = ModelRegistry(cfg, device="cpu")
    emb = reg.build_embedder("t")
    assert isinstance(emb, CapturingTorchEmbedder)
    assert captured["framework"] == "adaface" and captured["arch"] == "ir_101"
    assert captured["device"] == "cpu" and captured["color_order"] == ColorOrder.BGR
    assert captured["args"] == ("t", tmp_path / "w.pth")
    assert captured["code_path"] == tmp_path / "src"

    cfg._models_cfg["embedders"]["t"].pop("framework")
    with pytest.raises(ValueError, match="framework / arch"):
        ModelRegistry(cfg).build_embedder("t")


# ---- 5. benchmark 链路 ---------------------------------------------------
def test_benchmark_best_face_embedding_uses_quality_kwargs():
    from training.evaluation.evaluate_verification import best_face_embedding
    pipe = ModelRegistry(AppConfig()).build_pipeline("fake")
    vec, det_score, qscore, reason = best_face_embedding(pipe, _img())
    assert reason == "ok" and vec.shape == (16,)
    assert 0.0 <= qscore <= 1.0 and det_score == 0.95
