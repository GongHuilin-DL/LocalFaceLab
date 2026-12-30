"""Global configuration for LocalFaceLab."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
APP_VERSION = "1.0.0"


@dataclass
class ApiSettings:
    host: str = "127.0.0.1"
    port: int = 8000
    max_upload_mb: int = 20
    max_image_side: int = 2000
    max_video_mb: int = 300
    verify_threshold: float = 0.35
    default_pipeline: str = "buffalo_l"


@dataclass
class QualitySettings:
    det_score_min: float = 0.50
    interocular_min_px: float = 28.0
    sharpness_min: float = 35.0
    yaw_ratio_max: float = 0.30


@dataclass
class SearchSettings:
    match_threshold: float = 0.40
    candidate_threshold: float = 0.30
    top_k: int = 10
    aggregation: str = "max"          # max | mean | topk_mean
    topk_mean_k: int = 3
    min_quality_score: float = 0.20
    k_raw_multiplier: int = 20


@dataclass
class StorageSettings:
    db_path: str = "data/database/facelab.sqlite3"
    samples_dir: str = "data/samples"
    pending_dir: str = "data/samples/_pending"
    indexes_dir: str = "data/indexes"
    videos_dir: str = "data/videos"
    backups_dir: str = "data/backups"
    exports_dir: str = "data/exports"


@dataclass
class SecuritySettings:
    auth_enabled: bool = True          # 开发期可临时设 false（仅限本机）
    token_ttl_hours: float = 12.0
    bootstrap_username: str = "admin"


@dataclass
class IngestSettings:
    dedup_enabled: bool = True         # 视频抽帧近重复人脸抑制
    dedup_threshold: float = 0.85
    pending_retention_days: int = 30   # 待分配样本保留期（PIPL/GDPR 最小化原则）
    max_faces_per_video_task: int = 2000


def _assert_no_duplicate_keys(text: str, source: Path) -> None:
    """PyYAML 对重复键静默取后者；这里在加载前显式报错。

    历史问题：configs/models.yaml 曾出现两个 storage: 块，后者覆盖前者，
    导致 db_path / samples_dir / indexes_dir 等 5 项成为永远不会生效的死配置
    （恰好被 StorageSettings 的同名默认值掩盖，表面上完全正常）。
    """
    node = yaml.compose(text)
    stack = [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, yaml.MappingNode):
            seen: set[str] = set()
            for k, v in cur.value:
                key = getattr(k, "value", None)
                if key in seen:
                    raise ValueError(f"{source}: 配置项重复定义 {key!r}（第 {k.start_mark.line + 1} 行）；"
                                     "请合并为单个配置块")
                seen.add(key)
                stack.append(v)
        elif isinstance(cur, yaml.SequenceNode):
            stack.extend(cur.value)


class AppConfig:
    def __init__(self, models_yaml: Path | None = None):
        self.root = REPO_ROOT
        self.models_cfg_path = models_yaml or REPO_ROOT / "configs" / "models.yaml"
        self._models_cfg: dict[str, Any] = {}
        if self.models_cfg_path.exists():
            text = self.models_cfg_path.read_text(encoding="utf-8")
            _assert_no_duplicate_keys(text, self.models_cfg_path)
            self._models_cfg = yaml.safe_load(text) or {}
        self.api = ApiSettings(**(self._models_cfg.get("api") or {}))
        self.quality = QualitySettings(**(self._models_cfg.get("quality") or {}))
        self.search = SearchSettings(**(self._models_cfg.get("search") or {}))
        self.security = SecuritySettings(**(self._models_cfg.get("security") or {}))
        self.ingest = IngestSettings(**(self._models_cfg.get("ingest") or {}))
        st = StorageSettings(**(self._models_cfg.get("storage") or {}))
        self.benchmark_dir = REPO_ROOT / "model_benchmark"
        self.data_dir = REPO_ROOT / "data"
        self.models_dir = REPO_ROOT / "models"

        # 暴露为属性便于测试覆盖
        self.db_path = REPO_ROOT / st.db_path
        self.samples_dir = REPO_ROOT / st.samples_dir
        self.pending_dir = REPO_ROOT / st.pending_dir
        self.indexes_dir = REPO_ROOT / st.indexes_dir
        self.videos_dir = REPO_ROOT / st.videos_dir
        self.backups_dir = REPO_ROOT / st.backups_dir
        self.exports_dir = REPO_ROOT / st.exports_dir

    @property
    def insightface_root(self) -> Path:
        base = self._models_cfg.get("models_dir", "models/recognition")
        return REPO_ROOT / base / "insightface"

    def insightface_model_path(self, package: str, filename: str) -> Path:
        return self.insightface_root / package / filename

    def get(self, key: str, default: Any = None) -> Any:
        return self._models_cfg.get(key, default)

    def ensure_dirs(self) -> None:
        for p in (self.data_dir, self.db_path.parent, self.samples_dir, self.pending_dir,
                  self.indexes_dir, self.videos_dir, self.backups_dir, self.exports_dir,
                  self.benchmark_dir):
            p.mkdir(parents=True, exist_ok=True)

    def resolve(self, value: str) -> Path:
        """展开配置中的路径占位符。

        支持：{models_dir}（=仓库根/models）、{data_dir}（=仓库根/data）、
        {root}/{repo}（=仓库根）；另有不带下划线的别名 {models}/{data}。
        实现说明：仓库根从本文件位置推导（上三级目录），不依赖实例属性。
        """
        repo_root = Path(__file__).resolve().parents[3]
        models_dir = str(getattr(self, "models_dir", repo_root / "models"))
        data_dir = str(getattr(self, "data_dir", repo_root / "data"))
        mapping = {
            "models_dir": models_dir,
            "models_root": models_dir,
            "models": models_dir,
            "data_dir": data_dir,
            "data": data_dir,
            "root": str(repo_root),
            "repo": str(repo_root),
        }
        try:
            return Path(str(value).format(**mapping))
        except (KeyError, IndexError) as e:
            raise ValueError(f"无法解析路径占位符: {value!r}（{e}）") from e

