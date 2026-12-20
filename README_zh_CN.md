# LocalFaceLab · 本地人脸识别工作台

**本地部署 · 隐私优先 · 支持多模型与可持续维护的人脸身份库**

[English README](./README.md) · [详细中文操作与使用指南](./docs/USER_GUIDE_zh_CN.md)

LocalFaceLab 是一套以 Python + FastAPI 为后端、Vue 3 + Vite 为前端的本地人脸识别工作台。它**不是"识别一张照片"的演示程序**，而是一套人脸身份库的运维控制台：从图片、摄像头、视频、网络图片四类来源采集人脸 → 统一进入待分配池 → 人工指派身份 → 在当前激活管线的向量空间提取特征并建索引 → 支持开放集拒识的 1:1 / 1:N 检索 → 聚类核查、跨模型迁移、数据治理、备份恢复与审计。

> 当前版本：**V1.0（单机单卡）**，`app_version: 1.0.0`，已在 RTX 4070 Laptop（8GB）/ Windows 11 环境运行。

---

## ⚠️ 许可与模型权重说明（发布前必读）

本仓库**代码**采用 **MIT License**（见 [LICENSE](./LICENSE)）。**MIT 许可不覆盖模型权重、训练数据与人脸数据。**

- InsightFace 官方声明：推理代码库为 MIT，学术与商用均无限制；但**含标注的训练数据及用这些数据训练的模型仅限非商业研究用途**，手动下载与 Python 库自动下载同样受约束。`buffalo_l`、`antelopev2`、`buffalo_s`、`buffalo_m` 等开源模型包用于商业产品、SaaS API 或企业生产部署，需向 InsightFace AI Technology Limited 单独取得商业模型授权（联系：`recognition-oss-pack@insightface.ai`）。
- AdaFace、MagFace 及其他第三方模型/数据集的**代码许可、权重许可、训练数据许可相互独立**，使用前请逐项核对官方发布页。
- 人脸图像与特征属于高度敏感的个人身份相关数据，采集前须取得适当授权并遵守 PIPL、GDPR 等适用法规。本系统**不会**把人脸库自动上传云端。

模型权重、数据集、身份图片、特征向量、FAISS 索引、备份包均已由 [`.gitignore`](./.gitignore) 排除，**绝不随仓库分发**。详见 LICENSE 中的「许可范围与第三方资产声明」。

---

## 系统能做什么

| 能力 | 说明 |
|---|---|
| 多源采集 | 本地图片（选择文件 / 拖拽）、摄像头抓拍、视频抽帧、图片 URL 导入 |
| 人脸流水线 | SCRFD 检测 → 五点对齐（112×112）→ 质量门控 → 512 维特征 → 余弦 / FAISS 匹配 |
| 识别模式 | 1:1 人脸比对、1:N 检索与 Top-K 候选、开放集拒识 |
| 多人脸处理 | 检测全部人脸并在原图绘制检测框，由人工点击选中目标人脸 |
| 身份管理 | 身份增删改查、样本管理、身份合并、清单 CSV 导出、全库聚类核查 |
| 模型管理 | 管线（detector + embedder）注册与启用切换、`embeddings / index / 一致` 三列、重建索引 |
| 跨模型迁移 | `reextract` 把旧样本补提特征到目标（可为非当前）管线，切换零空窗 |
| 数据治理 | 待分配池、按期清理、文件完整性检查、系统体检（`ok` / `degraded`） |
| 运维能力 | 异步任务与进度轮询、角色用户、审计日志表达式搜索、zip 备份恢复、身份包导入导出 |

**核心设计原则**：人工在环（聚类只产出建议，绝不直接改库）；数据库是数据源，FAISS 是可重建索引；特征按 `model_id` 隔离；阈值参数在界面只读、在 `configs/models.yaml` 标定；V1.0 不引入任何分布式组件。

---

## 架构与技术栈

```
Vue 3 + Vite（npm） ── HTTP / REST（/api/v1）──> FastAPI 后端
                                                  │
                    ┌─────────────────────────────┼─────────────────────────────┐
                    │ 检测 / 对齐 / 质量 / 特征提取 · 识别服务 · 比对服务        │
                    │ 身份与样本服务 · 任务调度 · 模型注册 / 索引管理            │
                    └─────────────────────────────┼─────────────────────────────┘
                                                  │
                     SQLite（元数据） + FAISS（向量索引） + 本地文件存储
```

| 层次 | 选型 |
|---|---|
| 前端 | Vue 3、Vite、HTML/CSS/JS、hash 路由（`#admin`）、KeepAlive 状态保持 |
| 后端 | Python、FastAPI、Pydantic、SQLAlchemy |
| 推理 | ONNX Runtime GPU、PyTorch、InsightFace、SCRFD、ArcFace / AdaFace / MagFace |
| 存储 | SQLite、FAISS、本地文件（原图 / 对齐图 / 视频 / 权重 / 索引快照） |
| 配置 | `configs/models.yaml`（界面只读展示） |
| 视频 | FFmpeg / OpenCV |

已注册管线示例：`buffalo_l`（`scrfd_10gf_default` + `arcface_r50_buffalo_l`）、`antelopev2`（`scrfd_10gf_default` + `arcface_r100_antelopev2`）、`adaface_r101_scrfd`、`magface_r100_scrfd`，以及用于测试的 `fake` 管线。**识别、比对、聚类等一切按向量的操作只发生在当前激活管线的空间里**；一张脸的特征归属，在入库那一刻由当时的激活模型决定。

---

## 快速开始

### 环境要求

- Python 3.10+（建议 Anaconda / venv）、Node.js 18+ 与 npm
- NVIDIA GPU + 可用的 CUDA / cuDNN（纯 CPU 环境把 `onnxruntime-gpu` 换成 `onnxruntime`）
- 视频导入需要 `PATH` 中有 FFmpeg
- **安装前先确认** PyTorch × CUDA × ONNX Runtime GPU × FAISS 的兼容组合，再锁定版本号

### 1. 后端

```bash
conda create -n facelab python=3.10 -y
conda activate facelab
pip install -r requirements.txt

python -c "import torch; print(torch.cuda.is_available(), torch.cuda.get_device_name(0))"
python -c "import onnxruntime as ort; print(ort.get_available_providers())"
```

自行获取并合规放置模型权重到 `models/`（已被 git 忽略），然后启动 API（模块路径按实际入口调整）：

```bash
uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --reload
```

### 2. 模型权重

只通过官方渠道获取权重并遵守其许可。InsightFace Python 包可通过 `FaceAnalysis(name='buffalo_l')` 自动下载（在许可允许范围内），或把 ONNX 模型包放到 `~/.insightface/models/`；PyTorch / MXNet 训出的模型可导出 ONNX 后由同一库加载。**不要**把权重文件提交到 GitHub / Gitee。

### 3. 前端

```bash
cd frontend
npm install
npm run dev
```

浏览器打开 `http://localhost:5173/#admin`。Vite 开发服务器把 `/api/v1` 代理到后端；代理建议收窄到 `/api/v1`，避免 `/api/ext/*` 之类浏览器插件请求被转发而产生 404 噪声。

### 4. 首次登录

用部署时配置的管理员账号登录后，**立即到「设置」页修改密码**；再到「管理」页为日常使用创建 `viewer` / `operator` 账号。密码至少 8 位。

`getUserMedia` 要求安全上下文：`localhost` 可直接使用，**局域网 IP 访问需 HTTPS**。摄像头属于打开网页的那台客户端机器，不是后端服务器。

---

## 配置参数

所有阈值与质量门控在 `configs/models.yaml`，「设置」页**只读**展示，避免管理员随手改动导致线上口径漂移。

| 键 | 示例值 | 含义 |
|---|---|---|
| `api.verify_threshold` | 0.35 | 1:1 余弦阈值 |
| `search.match_threshold` | 0.4 | 1:N 命中阈值 |
| `search.candidate_threshold` | 0.3 | 候选 / ambiguous 阈值 |
| `search.top_k` | 10 | 返回 Top-K |
| `search.aggregation` | max | 身份级聚合策略 |
| `search.topk_mean_k` | 3 | Top-K 均值参数 |
| `search.min_quality_score` | 0.2 | 可检索的最低质量分 |
| `search.k_raw_multiplier` | 20 | 原始候选放大倍数 |
| `quality.det_score_min` | 0.5 | 检测置信度下限 |
| `quality.interocular_min_px` | 28 | 最小瞳距（像素） |
| `quality.sharpness_min` | 35 | 清晰度下限 |
| `quality.yaw_ratio_max` | 0.3 | 姿态 / 偏航门控 |
| `limits.max_upload_mb` | 20 | 图片上传上限 |
| `limits.max_video_mb` | 300 | 视频上传上限 |
| `limits.max_image_side` | 2000 | 图片最大边长 |
| `ingest.pending.retention_days` | 30 | 待分配样本保留天数 |

视频导入参数：`interval_s`、`max_frames`、`max_faces_per_frame`、`starts_s` / `ends_s`、`keep_video`、`dedup_threshold`（近重复人脸抑制）。

---

## 识别状态机

`matched` 命中 · `ambiguous` 有候选但低于匹配阈值（需人工确认） · `no_match` 无匹配 · `index_empty` 当前模型索引为空（通常刚切换管线，先去迁移） · `quality_rejected` 质量不足。

系统**不会强行把最相似的人当作识别结果**：候选可「并入此身份」，也可「查看样本」人工比对。

---

## 数据与隐私

- 所有采集来源先进入**待分配池**，再由人工指派身份。样本没有状态字段：`identity_id` 为空即 `pending`，已指派即 `active`。
- `data/`、`backups/`、`models/`、`*.db`、`*.faiss`、`*.onnx`、`*.zip` 全部被 git 忽略，**禁止 `git add -f` 强制添加**。
- 审计日志记录操作，但不写入原始图片或完整特征向量。
- 备份恢复在本地进行，恢复会覆盖当前库并自动生成 `pre_restore` 快照，执行前须先停止进行中的任务。
- 静态照片相似度不等于活体证明；若用于身份认证需另加活体检测模块。

---

## API 与运维速查

| 项 | 值 |
|---|---|
| API 前缀 | `/api/v1` |
| 索引一致性自检 | `GET /admin/index-status` |
| 待分配按期清理 | `/admin/purge-pending` |
| 任务进度 | 前端按 `task_id` 轮询 |
| 审计表达式字段 | `action actor entity_type entity_id details ts`；`=`、`!=`、`~=`（包含）、比较符、`AND / OR / NOT / ( )` |

---

## 版本路线

| 版本 | 目标 |
|---|---|
| **V1.0** | 单机单卡工作台（当前版本） |
| V2.0 | 单机多卡推理、GPU Worker 调度与吞吐优化 |
| V3.0 | 多机多卡、分布式检索与训练（PyTorch DDP） |

V1.0 尚未包含：训练/微调界面、统一评测报告（TAR@FAR、ROC、分人群指标、FPIR/FNIR）、WebSocket 进度推送、活体检测。

---

## 文档

- [README.md](./README.md) — 英文项目说明
- [docs/USER_GUIDE_zh_CN.md](./docs/USER_GUIDE_zh_CN.md) — **中文操作与使用指南（详细）**
- [docs/INTRO_zh_CN.md](./docs/INTRO_zh_CN.md) · [docs/INTRO_en.md](./docs/INTRO_en.md) — 项目简介
- [docs/GIT_COMMIT.md](./docs/GIT_COMMIT.md) — 首次提交文案与命令
- 系统内也自带「使用帮助」页

## 许可

仓库代码采用 MIT；模型权重、训练数据与人脸数据不在本许可范围内。全文及第三方资产声明见 [LICENSE](./LICENSE)。
