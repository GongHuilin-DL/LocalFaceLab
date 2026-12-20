"""schemas.py 时间字段类型守卫：*_at 字段必须是 datetime（而非 str）。

背景：str 类型导致"返回 ORM 对象/datetime"的端点在响应序列化阶段 500。
datetime 字段同时接受 datetime 对象与 ISO 字符串，JSON 输出统一为 ISO 字符串。
"""
from datetime import datetime
from typing import get_args

from app import schemas


def _is_datetimeish(annotation) -> bool:
    if annotation is datetime:
        return True
    return datetime in get_args(annotation)   # 覆盖 datetime | None


def test_out_schemas_time_fields_are_datetime():
    names = ["IdentityOut", "SampleOut", "FaceSampleOut", "TaskOut", "UserOut", "AuditOut"]
    checked = []
    for name in names:
        cls = getattr(schemas, name, None)
        if cls is None:
            continue
        for field in ("created_at", "updated_at", "finished_at"):
            if field in cls.model_fields:
                ann = cls.model_fields[field].annotation
                assert _is_datetimeish(ann), (
                    f"{name}.{field} 应为 datetime 类型（当前: {ann}）—— "
                    "请在 schemas.py 中把该字段从 str 改为 datetime"
                )
                checked.append(f"{name}.{field}")
    assert "IdentityOut.created_at" in checked, \
        "未找到 IdentityOut.created_at —— schemas.py 结构变化，请人工核对"
