# LocalFaceLab

**Local-first, privacy-first face recognition workbench.**

[中文文档 README_zh_CN.md](./README_zh_CN.md) · [操作与使用指南（中文）](./docs/USER_GUIDE_zh_CN.md)

LocalFaceLab is a locally deployed face recognition workbench built with Python + FastAPI on the backend and Vue 3 + Vite on the frontend. It is **not a "recognize one photo" demo**: it is a control console for building and maintaining a face identity database over time — ingest from images, webcams, videos and URLs, assign faces to identities, extract embeddings into per-model vector spaces, search with open-set rejection, and keep the whole system auditable, repairable and migratable.

> Current release: **V1.0 (single machine, single GPU)**, `app_version: 1.0.0`, verified on an RTX 4070 Laptop (8 GB) / Windows 11 environment.

---

## ⚠️ License & model weights notice

The source code in this repository is released under the **MIT License** (see [LICENSE](./LICENSE)). **The MIT license does not cover model weights, training data, or any face data.**

- InsightFace states that its inference codebase is MIT licensed with no academic or commercial restrictions, **but** the annotated training data and the models trained with those data are **available for non-commercial research purposes only**, for both manual and automatic model downloads. Public packages such as `buffalo_l`, `antelopev2`, `buffalo_s` and `buffalo_m` require a separate commercial model license from InsightFace AI Technology Limited for any commercial product, SaaS API or enterprise deployment (`recognition-oss-pack@insightface.ai`).
- AdaFace, MagFace and every other third-party model/dataset have **independent** code, weight and training-data licenses. Check each official release page before use.
- Face images and embeddings are highly sensitive personal data. Obtain appropriate authorization and comply with PIPL / GDPR and other applicable rules. This project does **not** upload face data to any cloud service.

Model weights, datasets, identity images, embeddings, FAISS indexes and backup archives are excluded by [`.gitignore`](./.gitignore) and are **never** distributed with this repository. See the "Scope and Third-Party Assets Notice" in LICENSE.

---

## What it does

| Capability | Detail |
|---|---|
| Multi-source ingestion | Local images (file picker + drag & drop), webcam capture, video frame extraction, image URL import |
| Face pipeline | SCRFD detection → 5-point alignment (112×112) → quality gating → 512-D embedding → cosine / FAISS matching |
| Recognition modes | 1:1 verification, 1:N identification with Top-K candidates, open-set rejection |
| Multi-face handling | All faces detected, bounding boxes drawn on the original image, human clicks the target face |
| Identity management | Identity CRUD, sample management, merge, CSV export, full-library clustering audit |
| Model management | Per-pipeline detector + embedder registration, activation switch, `embeddings / index / consistency` columns, index rebuild |
| Cross-model migration | `reextract` old samples into a target (possibly non-active) pipeline before switching, zero-downtime vector space preparation |
| Data governance | Pending pool, retention cleanup, file-integrity check, system health check (`ok` / `degraded`) |
| Operations | Async task queue with progress polling, role-based users, audit log with expression search, zip backup/restore, identity package import/export |

**Design principles:** human-in-the-loop (clustering only produces suggestions, never modifies the database automatically); database is the source of truth and FAISS is a rebuildable index; embeddings are isolated by `model_id`; parameters are read-only in the UI and calibrated in `configs/models.yaml`; no distributed components in V1.0.

---

## Architecture & tech stack

```
Vue 3 + Vite (npm)  ── HTTP / REST (/api/v1) ──>  FastAPI backend
                                                     │
                            ┌────────────────────────┼────────────────────────┐
                            │  detection / alignment / quality / embedding    │
                            │  recognition service · verification service     │
                            │  identity & sample services · task scheduler    │
                            └────────────────────────┼────────────────────────┘
                                                     │
                        SQLite (metadata)  +  FAISS (vector index)  +  file storage
```

| Layer | Choice |
|---|---|
| Frontend | Vue 3, Vite, HTML/CSS/JS, hash router (`#admin`), KeepAlive |
| Backend | Python, FastAPI, Pydantic, SQLAlchemy |
| Inference | ONNX Runtime GPU, PyTorch, InsightFace, SCRFD, ArcFace / AdaFace / MagFace |
| Storage | SQLite, FAISS, local filesystem (original / aligned images, videos, weights, index snapshots) |
| Config | `configs/models.yaml` (read-only in UI) |
| Video | FFmpeg / OpenCV |

Registered pipelines (example): `buffalo_l` (`scrfd_10gf_default` + `arcface_r50_buffalo_l`), `antelopev2` (`scrfd_10gf_default` + `arcface_r100_antelopev2`), `adaface_r101_scrfd`, `magface_r100_scrfd`, plus a `fake` pipeline used for testing. Only the **active pipeline's vector space** is used for recognition, comparison and clustering; a sample's embedding belongs to the model that was active at enrollment time.

---

## Quick start

### Prerequisites

- Python 3.10+ (Anaconda / venv recommended), Node.js 18+ and npm
- NVIDIA GPU with a working CUDA / cuDNN stack (CPU-only fallback: replace `onnxruntime-gpu` with `onnxruntime`)
- FFmpeg available on `PATH` for video import
- **Before installing**: verify the compatibility matrix of PyTorch × CUDA × ONNX Runtime GPU × FAISS, then pin versions.

### 1. Backend

```bash
conda create -n facelab python=3.10 -y
conda activate facelab
pip install -r requirements.txt

# Verify GPU inference
python -c "import torch; print(torch.cuda.is_available(), torch.cuda.get_device_name(0))"
python -c "import onnxruntime as ort; print(ort.get_available_providers())"
```

Place your licensed/legally obtained model weights under `models/` (ignored by git), then start the API (adjust the module path to the actual entry point):

```bash
uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --reload
```

### 2. Model weights

Obtain weights only through official channels and comply with their licenses. For InsightFace Python-package models, activation is done with `FaceAnalysis(name='buffalo_l')` (auto-download where allowed) or by placing an ONNX pack under `~/.insightface/models/`. Custom PyTorch / MXNet models can be exported to ONNX and loaded by the same library. Never commit weight files to GitHub or Gitee.

### 3. Frontend

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173/#admin`. The Vite dev server proxies `/api/v1` to the backend; keep the proxy narrowed to `/api/v1` so unrelated `/api/ext/*` extension requests are not forwarded.

### 4. First login

Log in with the administrator account configured for your deployment, then immediately change the password on the **Settings** page. Create separate `viewer` / `operator` accounts in **Management** for daily use. Passwords must be at least 8 characters.

`getUserMedia` requires a secure context: `localhost` works, but LAN access by IP requires **HTTPS**. The webcam belongs to the browser's machine, not to the backend server.

---

## Configuration

All thresholds and quality gates live in `configs/models.yaml`; the Settings page shows them **read-only** to avoid accidental operating-point drift.

| Key | Example | Meaning |
|---|---|---|
| `api.verify_threshold` | 0.35 | 1:1 cosine threshold |
| `search.match_threshold` | 0.4 | 1:N accept threshold |
| `search.candidate_threshold` | 0.3 | candidate / ambiguous threshold |
| `search.top_k` | 10 | Top-K results |
| `search.aggregation` | max | identity-level aggregation strategy |
| `search.topk_mean_k` | 3 | mean-over-Top-K parameter |
| `search.min_quality_score` | 0.2 | minimum quality to search |
| `search.k_raw_multiplier` | 20 | raw candidate multiplier |
| `quality.det_score_min` | 0.5 | detection confidence floor |
| `quality.interocular_min_px` | 28 | minimum interocular distance |
| `quality.sharpness_min` | 35 | sharpness floor |
| `quality.yaw_ratio_max` | 0.3 | yaw / pose gate |
| `limits.max_upload_mb` | 20 | max image upload |
| `limits.max_video_mb` | 300 | max video upload |
| `limits.max_image_side` | 2000 | max image side length |
| `ingest.pending.retention_days` | 30 | pending sample retention |

Video import parameters: `interval_s`, `max_frames`, `max_faces_per_frame`, `starts_s` / `ends_s`, `keep_video`, `dedup_threshold` (near-duplicate face suppression).

---

## Recognition status machine

`matched` (hit) · `ambiguous` (candidates below match threshold, needs human confirmation) · `no_match` (no match) · `index_empty` (active model has an empty index — usually just after a pipeline switch, migrate first) · `quality_rejected` (quality insufficient).

The system never force-returns the most similar identity. Candidates can be merged into an identity (`并入此身份`) or inspected against existing samples (`查看样本`).

---

## Data & privacy

- All ingestion sources first land in the **Pending Pool**; a human assigns them to an identity. A sample is `pending` when `identity_id` is empty and `active` once assigned.
- `data/`, `backups/`, `models/`, `*.db`, `*.faiss`, `*.onnx`, `*.zip` are ignored by git. **Do not force-add them.**
- Audit log records operations but never raw images or full embedding vectors.
- Backup/restore is local; restore overwrites the current database and automatically creates a `pre_restore` snapshot — stop running tasks first.
- Static-photo similarity is not liveness proof; add a dedicated liveness module if used for authentication.

---

## API & operations quick reference

| Item | Value |
|---|---|
| API prefix | `/api/v1` |
| Index consistency self-check | `GET /admin/index-status` |
| Pending retention cleanup | `/admin/purge-pending` |
| Task progress | frontend polls by `task_id` |
| Admin expression search | `action actor entity_type entity_id details ts`, `=`, `!=`, `~=` (contains), comparisons, `AND / OR / NOT / ( )` |

---

## Roadmap

| Version | Goal |
|---|---|
| **V1.0** | Single machine / single GPU workbench (this release) |
| V2.0 | Single machine multi-GPU inference, GPU worker scheduling, throughput optimization |
| V3.0 | Multi-node, distributed search and training (PyTorch DDP) |

Not yet in V1.0: model training/fine-tuning UI, unified benchmark report (TAR@FAR, ROC, demographic breakdown, FPIR/FNIR), WebSocket progress, liveness detection.

---

## Documentation

- [README_zh_CN.md](./README_zh_CN.md) — 中文项目说明
- [docs/USER_GUIDE_zh_CN.md](./docs/USER_GUIDE_zh_CN.md) — 中文操作与使用指南（详细）
- [docs/INTRO_zh_CN.md](./docs/INTRO_zh_CN.md) · [docs/INTRO_en.md](./docs/INTRO_en.md) — 项目简介
- [docs/GIT_COMMIT.md](./docs/GIT_COMMIT.md) — 首次提交文案与命令
- The application also ships an in-app **使用帮助** page.

## License

MIT for the code in this repository only. See [LICENSE](./LICENSE) for the full text and the third-party assets notice.
