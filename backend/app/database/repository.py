"""DB helper functions: settings KV, audit log, index-key allocation, queries.

约定：所有 ORM 主键在构造时显式赋值（gen_id()），不依赖数据库自增
（SQLite 的 String 主键不会自动生成 —— audit_logs.id 的教训）。
"""
from __future__ import annotations

import json
import re
import threading
from datetime import datetime

import numpy as np
from sqlalchemy import func, select, and_, not_, or_, text

from app.database.models import (
    AuditLog, FaceEmbedding, FaceSample, Identity, Setting, gen_id, utcnow,
)

_key_lock = threading.Lock()


def get_setting(session, key, default=None):
    row = session.get(Setting, key)
    if row is None:
        return default
    return json.loads(row.value)


def set_setting(session, key, value):
    row = session.get(Setting, key)
    v = json.dumps(value, ensure_ascii=False)
    if row is None:
        session.add(Setting(key=key, value=v))
    else:
        row.value = v


# 计数器不能只靠 settings：备份恢复 / 身份包导入 / 历史数据可能带来更大的
# index_key，若计数器落后，分配出的 key 会撞 face_embeddings.index_key 唯一约束。
# 因此每次分配都取 max(计数器+1, 库内 max(index_key)+1)，由 SQLite 原子完成。
_KEY_UPSERT = text(
    "INSERT INTO settings(key, value) "
    "SELECT 'index.next_key', CAST(COALESCE(MAX(index_key), 0) + 1 AS TEXT) "
    "FROM face_embeddings WHERE true "
    "ON CONFLICT(key) DO UPDATE SET value = CAST("
    "MAX(CAST(value AS INTEGER) + 1, "
    "(SELECT COALESCE(MAX(index_key), 0) + 1 FROM face_embeddings)) AS TEXT) "
    "RETURNING CAST(value AS INTEGER)"
)


def next_index_key(session) -> int:
    """全局唯一 index_key 分配（FAISS id 与 DB 行一一对应）。

    原实现在进程锁内用「当前 session 读 setting → +1 → 写回」，
    并发事务（视频任务线程 + API 请求）各自读到相同旧值时会分配重复 key，
    进而触发 FaceEmbedding.index_key 唯一约束冲突 / FAISS id 串位；
    计数器落后于库内已有 key（恢复备份后）也会造成同样的冲突。
    现改为在调用方事务内以 SAVEPOINT 执行 SQLite 原子 UPSERT ... RETURNING，
    由数据库写锁串行化，且不额外开启连接。
    """
    with _key_lock:
        try:
            # 与调用方共用同一连接/事务：独立连接会再次触发 engine 的
            # connect 事件（PRAGMA journal_mode=WAL），在有活动写事务时
            # 切换日志模式会导致 "database disk image is malformed"。
            # SAVEPOINT 保证 UPSERT 失败时不影响外层事务。
            with session.begin_nested():
                value = session.execute(_KEY_UPSERT).scalar()
            if value is not None:
                return int(value)
        except Exception:  # noqa: BLE001  SQLite < 3.35 无 RETURNING 时降级
            pass
        cur = int(get_setting(session, "index.next_key", 0)) + 1
        set_setting(session, "index.next_key", cur)
        return cur


def audit(session, action, entity_type=None, entity_id=None, detail=None, actor="api"):
    """记录审计日志。兼容位置参数与关键字参数两种调用形式。

    上一版误加了 keyword-only 限制（`*`），导致 user_service / ingest 的
    位置参数调用在运行时 TypeError（这两条路径当时没有单测覆盖，
    所以测试全绿但运行时炸）—— 由 tests/test_repository.py 守卫防复发。
    """
    session.add(AuditLog(
        id=gen_id(), ts=utcnow(), action=action,
        entity_type=entity_type, entity_id=entity_id,
        detail=json.dumps(detail, ensure_ascii=False) if detail else None,
        actor=actor,
    ))


def count_embeddings(session, model_id) -> int:
    return session.scalar(select(func.count()).select_from(FaceEmbedding)
                          .where(FaceEmbedding.model_id == model_id)) or 0


def model_ids(session) -> list[str]:
    return [r[0] for r in session.execute(select(FaceEmbedding.model_id).distinct()).all()]


def embedding_rows_by_keys(session, model_id, keys):
    rows = (session.execute(
        select(FaceEmbedding.index_key, FaceSample.id, FaceSample.identity_id, Identity.display_name)
        .join(FaceSample, FaceEmbedding.sample_id == FaceSample.id)
        .outerjoin(Identity, FaceSample.identity_id == Identity.id)
        .where(FaceEmbedding.model_id == model_id,
               FaceEmbedding.index_key.in_([int(k) for k in keys])))
        .all())
    return {r[0]: {"sample_id": r[1], "identity_id": r[2], "display_name": r[3]} for r in rows}


def all_vectors_for_model(session, model_id):
    rows = session.execute(
        select(FaceEmbedding.index_key, FaceEmbedding.vector, FaceEmbedding.dim)
        .where(FaceEmbedding.model_id == model_id)).all()
    keys = [r[0] for r in rows]
    dim = rows[0][2] if rows else 0
    vecs = np.zeros((len(rows), dim), np.float32)
    for i, r in enumerate(rows):
        vecs[i] = np.frombuffer(r[1], dtype=np.float32)
    return np.asarray(keys, np.int64), vecs, dim


def query_identities_page(session, q=None, page=1, page_size=20,
                          sort_by="created_at", order="desc", preview_limit=8):
    """身份服务端分页 + 全局排序 + 每身份预览样本 id（批次 10 自 v1.py 下沉至此）。
    样本计数口径：identity_id 非空的样本（= active；pending 通过外连接自然不计入）。"""
    cnt = (select(FaceSample.identity_id, func.count().label("n"))
           .group_by(FaceSample.identity_id).subquery())
    n_cnt = func.coalesce(cnt.c.n, 0)
    base = select(Identity, n_cnt.label("n")).outerjoin(cnt, cnt.c.identity_id == Identity.id)
    if q:
        like = f"%{q}%"
        base = base.where(or_(Identity.display_name.ilike(like),
                              Identity.external_id.ilike(like)))
    total = session.scalar(select(func.count()).select_from(base.subquery())) or 0
    col = {"name": Identity.display_name, "created_at": Identity.created_at,
           "samples": n_cnt}[sort_by]
    stmt = base.order_by(col.desc() if order == "desc" else col.asc(), Identity.id)
    rows = session.execute(stmt.offset((page - 1) * page_size).limit(page_size)).all()

    preview: dict[str, list[str]] = {}
    if preview_limit > 0:
        ids = [r[0].id for r in rows]
        if ids:
            srows = session.execute(
                select(FaceSample.id, FaceSample.identity_id)
                .where(FaceSample.identity_id.in_(ids))
                .order_by(FaceSample.created_at.asc(), FaceSample.id)).all()
            for sid, iid in srows:
                lst = preview.setdefault(iid, [])
                if len(lst) < preview_limit:
                    lst.append(sid)
    return {"total": int(total), "page": page, "page_size": page_size,
            "items": [{"id": it.id, "display_name": it.display_name,
                       "external_id": it.external_id, "notes": it.notes, "status": it.status,
                       "created_at": it.created_at.isoformat() if it.created_at else None,
                       "sample_count": int(n or 0), "preview": preview.get(it.id, [])}
                      for it, n in rows]}


def query_audit(session, action=None, entity_type=None, entity_id=None,
                limit=100, offset=0, expr=None, sort_by="ts", order="desc"):
    """审计查询：迷你表达式（expr）+ 排序。

    expr 语法：字段 运算符 值，AND / OR / NOT / 括号 组合；
      字段 ∈ action|actor|entity_type|entity_id|detail|ts
      运算符 ∈ = != ~=（包含） > >= < <=（ts 比较）
      裸词（无运算符）→ 在五个文本字段中模糊匹配（批次 23：搜索框可直接输任意词）
    """
    stmt = select(AuditLog)
    if expr:
        stmt = stmt.where(parse_audit_expr(expr))
    if action:
        stmt = stmt.where(AuditLog.action == action)
    if entity_type:
        stmt = stmt.where(AuditLog.entity_type == entity_type)
    if entity_id:
        stmt = stmt.where(AuditLog.entity_id == entity_id)
    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    col = {"ts": AuditLog.ts, "actor": AuditLog.actor, "action": AuditLog.action,
           "entity_type": AuditLog.entity_type, "entity_id": AuditLog.entity_id}[sort_by]
    stmt = stmt.order_by(col.desc() if order == "desc" else col.asc(), AuditLog.id)
    rows = list(session.scalars(stmt.offset(offset).limit(limit)).all())
    return rows, int(total)


# ======================================================================
# 审计表达式引擎 + 分组统计（只生成参数化条件，不拼 SQL）
# ======================================================================
_AUDIT_TEXT_FIELDS = ("action", "actor", "entity_type", "entity_id", "detail")
_AUDIT_OPS = ("=", "!=", "~=", "~", ">", ">=", "<", "<=")
_AUDIT_OPS_RE = r"~=|!=|>=|<=|=|>|<|~"


def _parse_dt(v: str):
    v = (v or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S",
                "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(v, fmt)
        except ValueError:
            continue
    raise ValueError(f"时间无法解析：{v!r}（示例 2025-01-31 或 2025-01-31 10:00）")


def _audit_cond(field: str, op: str, val: str):
    if field != "ts" and field not in _AUDIT_TEXT_FIELDS:
        raise ValueError(f"未知字段 {field!r}；可用：ts action actor entity_type entity_id detail")
    col = {"ts": AuditLog.ts, "action": AuditLog.action, "actor": AuditLog.actor,
           "entity_type": AuditLog.entity_type, "entity_id": AuditLog.entity_id,
           "detail": AuditLog.detail}[field]
    if field == "ts":
        v = _parse_dt(val)
        return {">": col > v, ">=": col >= v, "<": col < v, "<=": col <= v,
                "=": col == v, "!=": col != v}[op]
    if op in ("~", "~="):
        return col.ilike(f"%{val}%")
    if op == "=":
        return col == val
    if op == "!=":
        return col != val
    raise ValueError(f"文本字段不支持 {op!r}（文本字段用 = != ~=；比较运算仅 ts 支持）")


def _strip_quotes(v: str) -> str:
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    return v


def parse_audit_expr(expr: str):
    """把审计查询表达式编译为 SQLAlchemy 条件。所有语法错误一律 ValueError
    （端点映射为 400），绝不抛 IndexError（批次 23 修复：裸词导致 take() 越界 → 500）。"""
    tokens = re.findall(r'\(|\)|"[^"]*"|\'[^\']*\'|[^\s()]+', expr or "")
    pos = 0

    def peek():
        return tokens[pos] if pos < len(tokens) else None

    def take():
        nonlocal pos
        if pos >= len(tokens):
            # 悬空运算符（如 "action="）/ 括号未闭合时不能抛 IndexError，
            # 端点只会把 ValueError 映射成 400，IndexError 会变成 500。
            raise ValueError("表达式意外结束（缺少值或右括号）")
        t = tokens[pos]
        pos += 1
        return t

    def parse_or():
        left = parse_and()
        while peek() and peek().upper() == "OR":
            take()
            left = or_(left, parse_and())
        return left

    def parse_and():
        left = parse_unit()
        while True:
            t = peek()
            if t is None or t == ")" or t.upper() == "OR":
                break
            if t.upper() == "AND":
                take()
            left = and_(left, parse_unit())      # 相邻条件 = 隐式 AND
        return left

    def parse_unit():
        t = peek()
        if t is None:
            raise ValueError("表达式意外结束")
        if t.upper() == "NOT":
            take()
            return not_(parse_unit())
        if t == "(":
            take()
            e = parse_or()
            if peek() != ")":
                raise ValueError("缺少右括号 )")
            take()
            return e
        return parse_cond()

    def parse_cond():
        t = take()
        m = re.match(rf'^([A-Za-z_][A-Za-z0-9_]*)({_AUDIT_OPS_RE})(.+)$', t, re.S)
        if m:
            field, op, val = m.group(1).lower(), m.group(2), m.group(3)
        else:
            m2 = re.match(rf'^([A-Za-z_][A-Za-z0-9_]*)({_AUDIT_OPS_RE})$', t)
            if m2:
                # 形如 `detail~=`：字段+运算符同词、值在下一个 token
                field, op = m2.group(1).lower(), m2.group(2)
                val = take()
                if val is None:
                    raise ValueError("条件缺少值")
            elif peek() is not None and peek() in _AUDIT_OPS:
                # 三段式：字段 运算符 值
                field = t.lower()
                op = take()
                val = take()
                if val is None:
                    raise ValueError("条件缺少值")
            elif peek() is None or peek().upper() in ("AND", "OR") or peek() == ")":
                # 裸词 → 模糊搜索（批次 23）：五个文本字段任一包含即命中
                term = _strip_quotes(t)
                if not term:
                    raise ValueError("空的搜索词")
                like = f"%{term}%"
                return or_(*[getattr(AuditLog, f).ilike(like) for f in _AUDIT_TEXT_FIELDS])
            else:
                op = take()
                raise ValueError(f"条件格式应为：字段 运算符 值（得到 {t!r} {op!r}）；"
                                 "运算符可用 = != ~= > >= < <=，值含空格请用引号；"
                                 "裸词将作为模糊搜索词")
        return _audit_cond(field, op, _strip_quotes(val))

    e = parse_or()
    if peek() is not None:
        raise ValueError(f"无法解析的片段：{peek()!r}")
    return e


def audit_group_counts(session, group_by, expr=None, action=None,
                       entity_type=None, entity_id=None, limit=50):
    """按字段分组计数（可与表达式过滤叠加），按计数降序。"""
    col = {"action": AuditLog.action, "actor": AuditLog.actor,
           "entity_type": AuditLog.entity_type, "entity_id": AuditLog.entity_id}[group_by]
    stmt = select(col.label("k"), func.count().label("n")).group_by(col)
    if expr:
        stmt = stmt.where(parse_audit_expr(expr))
    if action:
        stmt = stmt.where(AuditLog.action == action)
    if entity_type:
        stmt = stmt.where(AuditLog.entity_type == entity_type)
    if entity_id:
        stmt = stmt.where(AuditLog.entity_id == entity_id)
    rows = session.execute(stmt.order_by(func.count().desc()).limit(limit)).all()
    return [{"key": r[0] if r[0] is not None else "(空)", "count": int(r[1])} for r in rows]
