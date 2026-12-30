# 更新日志

## v1.0.0

本地人脸识别工作台首个公开版本：FastAPI 后端 + Vue 3 前端，单机单卡运行。

- 多源采集（图片 / 摄像头 / 视频 / URL）→ 待分配池 → 人工指派身份
- SCRFD 检测 → 五点对齐 → 质量门控 → 512 维特征 → 余弦 / FAISS 匹配
- 1:1 比对、1:N 检索与 Top-K 候选、开放集拒识（matched / ambiguous / no_match / index_empty / quality_rejected）
- 身份增删改查、样本管理、身份合并、全库聚类核查、跨模型迁移（reextract）
- 管线注册与切换、索引重建、角色权限、审计表达式搜索、zip 备份恢复、身份包导入导出
- 异步任务进度轮询与 WebSocket 推送、任务取消与终态对账

## v1.0.0 代码审计修复（本次提交）

- 补齐缺失的 `app/models/` 包（数据结构、推理实现、管线注册表），修复服务无法启动与 4 个测试模块无法收集
- 修复跨模型迁移写错特征命名空间、读不到真实目录下的对齐图、上限口径错误、索引同步失败被静默吞掉；支持旧命名空间重挂
- 修复 `configs/models.yaml` 的重复 `storage` 键（后者静默覆盖前者），并在配置加载时增加重复键检测
- 修复 `index_key` 分配在并发/恢复备份后撞唯一约束；补齐 `IndexManager.ready/consistent`
- 修复审计表达式悬空运算符抛 IndexError（500）而非 ValueError（400）
- 修复样本文件读取的路径前缀误判；清理残留副本文件与 `views/` 未引用目录
- 修正核对脚本标记、补齐 RUNBOOK / CHANGELOG / docs/UAT 三份文档
