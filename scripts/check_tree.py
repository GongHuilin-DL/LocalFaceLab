#!/usr/bin/env python3
"""LocalFaceLab 本地树核对 v3（批次 22）——防"多轮补丁漂移"。

用法：python scripts/check_tree.py [repo_root]
v3 变更（按实测反馈适配）：
  - tests 位置兼容：根 tests/ 或 backend/tests/ 均可（你的布局是根 tests/）
  - session.js 标记修正（此前 tasks-socket 标记被误并入 session 条目）
  - 新增 tasks-socket.js 条目；App.vue 增补 onTaskEvent；Settings 增补 isAdmin/integrity_purge
判定：must 必须包含；once 必须恰好 1 次（抓重复应用）；never 不得出现（已知坏味道）。
退出码：0 全过；1 有问题。
"""
from __future__ import annotations

import sys
from pathlib import Path

FE = "frontend/src"
BE = "backend"

# (文件, must, once, never)
CHECKS = [
    (f"{BE}/app/api/v1.py",
     ["query_identities_page", "/tasks/{task_id}/cancel", "_heal_task_state",
      'require_role("operator")', "cluster_global_commit"],
     [], ["FaceSample.status"]),
    (f"{BE}/app/api/admin.py",
     ['require_role("admin")', "integrity", "integrity_purge", "reextract", "audit_group_counts"],
     ["/audit/export"], ["# ② 追加"]),
    (f"{BE}/app/services/task_service.py",
     ["_broadcast", "attach_loop", "cancelled"],
     [], []),
    (f"{BE}/app/services/ingest_service.py",
     ["request_cancel", "_cancel_ids", "_finish_cancelled", "sample_ids"],
     [], ["# q = assess_face"]),
    (f"{BE}/app/services/cluster_service.py",
     ["commit_video", "commit_global", "identity_id.is_(None)", "_read_aligned_image"],
     [], []),
    (f"{BE}/app/database/repository.py",
     ["parse_audit_expr", "audit_group_counts", "query_identities_page"],
     [], []),
    (f"{BE}/app/services/model_service.py", ["list_models"], [], []),

    (f"{FE}/App.vue",
     ["KeepAlive", "setMe", "task-badge", "样本管理", "useTheme", "onTaskEvent"],
     [], []),
    (f"{FE}/session.js",
     ["pendingSampleIdentity", "pendingWorkbenchBlob", "canWrite"],
     [], []),
    (f"{FE}/tasks-socket.js",
     ["ws/tasks", "onTaskEvent", "wsConnected"],
     [], []),
    (f"{FE}/pages/VideoImport.vue",
     ["任务历史", "接入轮询", "fetchPendingIds", "taskResult?.sample_ids", "api.alignedUrl",
      "canWrite", "normGroup"],
     [], ["loadBatchFrom", "blobUrls"]),
    (f"{FE}/pages/PendingPool.vue",
     ["从 URL 导入", "onActivated", "bulkAssign", "canWrite", 'v-if="writable"', 'v-if="isAdmin"'],
     [], []),
    (f"{FE}/pages/SampleAdmin.vue",
     ["合并到", "送工作台", "exportRoster", "pendingSampleIdentity", "moveOne"],
     [], []),
    (f"{FE}/pages/Admin.vue",
     ["用户管理", "审计日志", "身份包", "sysFlat"],
     [], []),
    (f"{FE}/pages/Help.vue", ["使用帮助", "角色与权限"], [], []),
    (f"{FE}/pages/Camera.vue", ["自动识别", "onDeactivated"], [], []),
    (f"{FE}/pages/Settings.vue",
     ["跨模型特征迁移", "isAdmin", "integrity_purge"],
     [], []),
    (f"{FE}/pages/ImageWorkbench.vue",
     ["批量入库", "1:1", "pendingWorkbenchBlob", "canWrite"],
     [], []),
    (f"{FE}/components/FacePanel.vue",
     ["查看样本", "验证身份", "writable", "并入此身份"],
     [], []),
    (f"{FE}/pages/Identities.vue",
     ["全库聚类核查", "待执行清单", "跨模型特征迁移", "canWrite", 'v-if="isAdmin"'],
     [], []),
    (f"{FE}/theme.js", ["useTheme"], [], []),
    (f"{FE}/api.js", ["alignedUrl", "tokenQ"], [], []),
    (f"{FE}/auth.js", ["authed", "downloadFile"], [], []),
    (f"{FE}/styles.css", ["--panel-2"], [], []),
    ("scripts/smoke.mjs", ["RBAC", "admin/system"], [], []),
    ("RUNBOOK.md", ["角色矩阵", "备份"], [], []),
    ("CHANGELOG.md", ["v1.0.0"], [], []),
    ("docs/UAT.md", ["验收", "viewer"], [], []),
]

# 测试文件位置兼容：根 tests/ 或 backend/tests/ 任一存在即可
TEST_FILES = ["test_audit_expr.py", "test_ingest_cancel.py", "test_identities_page.py"]
TEST_DIRS = ["tests", "backend/tests"]

MUST_EXIST = [
    f"{FE}/pages/PendingPool.vue",
    f"{FE}/pages/SampleAdmin.vue",
]

def _detect_root() -> Path:
    here = Path(__file__).resolve().parent
    if (here.parent / "backend").exists() or (here.parent / "frontend").exists():
        return here.parent
    return Path(".")

def _test_path(root: Path, name: str):
    for d in TEST_DIRS:
        p = root / d / name
        if p.exists():
            return p
    return None

def check(root: Path) -> int:
    bad = 0
    print(f"== LocalFaceLab 本地树核对（根：{root.resolve()}）==\n")
    for rel, musts, onces, nevers in CHECKS:
        p = root / rel
        if not p.exists():
            print(f"✕ 缺文件  {rel}")
            bad += 1
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        probs = []
        for m in musts:
            if m not in text:
                probs.append(f"缺标记「{m}」")
        for m in onces:
            c = text.count(m)
            if c != 1:
                probs.append(f"「{m}」出现 {c} 次（应为 1 —— 检查补丁是否重复应用）")
        for m in nevers:
            if m in text:
                probs.append(f"含已知坏味道「{m}」")
        if probs:
            bad += 1
            print(f"✕ {rel}")
            for x in probs:
                print(f"    - {x}")
        else:
            print(f"✓ {rel}")
    print()
    for rel in MUST_EXIST:
        if (root / rel).exists():
            print(f"✓ 存在  {rel}")
        else:
            print(f"✕ 缺文件  {rel}")
            bad += 1
    for name in TEST_FILES:
        p = _test_path(root, name)
        if p:
            print(f"✓ 存在  {p.relative_to(root)}")
        else:
            print(f"✕ 缺测试  {name}（应在根 tests/ 或 backend/tests/）")
            bad += 1
    print("\n注：静态标记核对；运行时行为以 pytest + smoke 为准。")
    print("    FacePanel / 后端四文件 / 三份文档的 ✕ = 待融合项（见批次 22 清单）。")
    print(f"== 结果：{'全部通过' if bad == 0 else str(bad) + ' 个问题'} ==")
    return 1 if bad else 0

def main() -> int:
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else _detect_root()
    return check(root)

if __name__ == "__main__":
    sys.exit(main())
