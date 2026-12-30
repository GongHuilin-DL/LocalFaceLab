# 验收测试清单（UAT）

面向部署后的人工验收；自动化部分见 `scripts/smoke.mjs` 与 `pytest -q`。
所有结论以「数据库是数据源、FAISS 是可重建索引」为准绳。

## 1. 登录与权限

| 用例 | 预期 |
|---|---|
| 首次启动 | 生成 `data/bootstrap_admin.txt`，可登录并修改密码（密码至少 8 位） |
| admin 访问 `/api/v1/admin/system` | 200，返回 counts 与 integrity |
| operator 访问 `/api/v1/admin/audit` | 403 |
| viewer 新建身份 | 403；viewer 读接口正常 |
| 停用 viewer 后带旧令牌访问 | 401 |

## 2. 采集与指派

| 用例 | 预期 |
|---|---|
| 上传含多人脸图片 | 检测全部人脸并绘框，人工点选后再入库 |
| 图片 / 摄像头 / 视频 / URL 四类来源 | 全部先进入待分配池（`identity_id` 为空） |
| 指派身份 | 样本出现在身份详情，`sample_count` 增加 |
| 低于质量门控的脸 | `quality_rejected`，给出 reasons，不入库 |
| 视频任务取消 | 已入库部分保留，任务终态 `cancelled`，`sample_ids` 与 `pending_faces` 对账一致 |

## 3. 识别与开放集拒识

| 用例 | 预期 |
|---|---|
| 库内人员 1:1 比对 | `matched` 且 similarity >= `api.verify_threshold` |
| 1:N 检索 | 返回 Top-K 候选、身份级聚合分数与阈值 |
| 陌生人图片 | `no_match` 或 `ambiguous`，系统不强行认人 |
| 候选处理 | 可「并入此身份」或「查看样本」人工比对 |
| 当前管线索引为空 | `index_empty`，提示先迁移特征 |

## 4. 模型与迁移（重点）

| 用例 | 预期 |
|---|---|
| 模型表 | 显示 embeddings / index / 一致 三列 |
| 切换激活管线 | 新入库样本按新管线提特征；旧样本在新空间暂无特征 |
| `POST /admin/reextract` | 用目标管线为旧样本补特征，写入管线名命名空间，索引同步写入 |
| 重复执行迁移 | `processed` 递减至 0，`skipped_have` 递增；不因样本总数超上限而报错 |
| 迁移后识别 | 新管线不再 `index_empty`，1:N 能命中旧样本身份 |
| 勾选覆盖重算 | 旧 index_key 先移除再以同 key 写入新向量，索引计数不增长 |
| `overwrite` 后重建索引 | `embeddings == index_count`，检索结果不变 |
| 非法管线名 | 400（不是 500） |

## 5. 聚类核查与数据治理

| 用例 | 预期 |
|---|---|
| 全库聚类核查 | 只产出建议与冲突/拆分提示，绝不直接改库 |
| 显式 commit | 逐动作事务，单动作失败不影响其余 |
| 按期清理 pending | `POST /admin/purge-pending` 删除过期样本与对应索引键 |
| 完整性清理 | 预览 → 确认两段式，仅清理原图与对齐图均缺失的记录 |

## 6. 备份、审计与运维

| 用例 | 预期 |
|---|---|
| 备份 → 删除库/索引/图片 → 恢复 | 数据、图片与索引完整，`pre_restore` 快照存在 |
| 恢复 dry-run | `dry_run=true`，不触碰现有数据 |
| 有 running 任务时恢复 | 拒绝并提示 |
| 审计表达式搜索 | AND / OR / NOT / 括号、裸词模糊、CSV 导出均正常 |
| 阈值界面 | 只读展示，改动须在 `configs/models.yaml` 标定 |
| 任务进度 | 轮询与 WebSocket 推送一致，终态可自愈 |

## 7. 已知边界（V1.0）

无训练/微调界面、无统一评测报告、无活体检测；静态照片相似度不构成活体证明。
模型权重与训练数据的商用授权须单独核对（见 LICENSE 第三方资产声明）。
