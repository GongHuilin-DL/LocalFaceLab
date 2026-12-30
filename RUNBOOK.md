# LocalFaceLab 运维手册（V1.0 单机单卡）

## 角色矩阵

| 角色 | 读接口 | 写接口（POST/PUT/DELETE） | `/api/v1/admin/*` | 典型用途 |
|---|---|---|---|---|
| viewer | 允许 | 403 | 403 | 只看身份库与识别结果 |
| operator | 允许 | 允许 | 403 | 日常采集、指派身份、聚类核查 |
| admin | 允许 | 允许 | 允许 | 用户管理、备份恢复、重建索引、跨模型迁移、数据治理 |

判定在 `api/deps.py::auth_guard`：按 HTTP 方法与路径推导所需角色，
`/api/v1/admin` 前缀一律要求 admin；`require_role()` 为显式第二道闸。
令牌为 HMAC 签名的无状态令牌（TTL 默认 12h），无吊销表 —— 停用用户即可立即失效。

## 启动与自检

```
conda create -n facelab python=3.10 -y && conda activate facelab
pip install -r requirements.txt
python scripts/check_environment.py
python scripts/check_tree.py .
uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
cd frontend && npm install && npm run dev     # http://localhost:5173/#admin
node scripts/smoke.mjs http://localhost:8000 --token <admin_token>
python -m pytest -q
```

首次启动自动生成管理员一次性密码，写入 `data/bootstrap_admin.txt`；
登录后立即到「设置」页改密码并删除该文件。忘记密码可用
`python scripts/manage_admin.py reset-password`。

## 备份与恢复

- 备份：`POST /api/v1/admin/backup`（`include_images` 控制是否打包样本图片），
  产物在 `data/backups/`，含 `manifest.json`、SQLite 一致性快照、`.faiss` 索引、图片。
- 恢复：`POST /api/v1/admin/restore`，先 `confirm=false` 预览，再 `confirm=true` 执行；
  执行前自动 `pre_restore` 快照，且拒绝在 running 任务存在时恢复。
- 恢复会覆盖当前库、重建引擎并清空 FAISS 内存缓存；完成后用
  `GET /api/v1/admin/index-status` 核验每个管线的 `embeddings == index_count`。
- 索引永远可从数据库重建：`POST /api/v1/admin/reindex`。

## 切换模型与迁移

切换管线后旧样本不会自动获得新管线特征，需执行
`POST /api/v1/admin/reextract`（`pipeline` 可指向非当前管线），重复执行至
`processed=0`。单次上限 500（按**待迁移数**计），大库用 `identity_ids` 分批。
返回值中的 `index_synced` / `index_error` 表示索引同步是否成功；失败时用 reindex 兜底。

## 常见故障

| 现象 | 排查 |
|---|---|
| `index_empty` / 识别总无命中 | 看设置页「embeddings / index / 一致」三列；对当前管线执行 reextract |
| `degraded` 健康状态 | 模型权重缺失或 warmup 失败，检查 `models/` 与 `scripts/check_environment.py` |
| 体检 `missing_original/aligned > 0` | `POST /api/v1/admin/integrity/purge` 两段式清理失效记录 |
| 摄像头打不开 | getUserMedia 需安全上下文：localhost 可用，局域网 IP 需 HTTPS |

> 人脸图像与特征属于敏感个人信息，采集前须取得授权并遵守 PIPL / GDPR；
> 静态照片相似度不构成活体证明。模型权重许可见 LICENSE 与 README「许可与模型权重说明」。
