"""运行记录、运行事件、待人工清单、决策记录与自动执行授权的 SQLite 持久化。"""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from ..core.run_advance import RUN_STAGE_ORDER
from .db import _connect, _now

RUN_STAGES = RUN_STAGE_ORDER
RUN_STAGE_LABELS = {
    "scan": "扫描",
    "match": "匹配作品",
    "preview": "模板与预览",
    "execute": "执行",
    "done": "完成",
}


def _run_from_row(row: sqlite3.Row) -> dict[str, Any]:
    try:
        groups = json.loads(row["groups"] or "[]")
    except (TypeError, ValueError):
        groups = []
    try:
        snapshot = json.loads(row["snapshot"] or "{}")
    except (TypeError, ValueError):
        snapshot = {}
    stage = str(row["stage"] or "scan")
    return {
        "id": row["id"],
        "scan_id": row["scan_id"],
        "stage": stage,
        "stage_label": RUN_STAGE_LABELS.get(stage, stage),
        "status": row["status"],
        "preset_id": row["preset_id"],
        "operation_id": row["operation_id"],
        "groups": groups if isinstance(groups, list) else [],
        "snapshot": snapshot if isinstance(snapshot, dict) else {},
        "lock_owner": row["lock_owner"],
        "lock_expires_at": row["lock_expires_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _run_row(conn: sqlite3.Connection, run_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()


def ensure_run(
    scan_id: str,
    groups: list[dict[str, Any]] | None = None,
    preset_id: str | None = None,
    naming_preset_id: str | None = None,
) -> dict[str, Any]:
    """取这次扫描对应的运行；没有就新建一条。一次扫描从开始到完成算一次运行。

    本次运行使用的命名预设记在 snapshot.naming_preset_id：自动推进时以此为准，
    中途在界面上换预设不会让前后步骤用不同的命名规则。
    """
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM runs WHERE scan_id = ? AND status = 'active' "
            "ORDER BY created_at DESC LIMIT 1",
            (scan_id,),
        ).fetchone()
        if row is not None:
            updates: list[str] = []
            values: list[Any] = []
            if groups and not json.loads(row["groups"] or "[]"):
                updates.append("groups = ?")
                values.append(json.dumps(groups, ensure_ascii=False))
            try:
                snapshot = json.loads(row["snapshot"] or "{}")
            except (TypeError, ValueError):
                snapshot = {}
            # 进入执行阶段后不再改这个记录：避免自动推进中途换预设导致前后不一致。
            if (
                naming_preset_id
                and snapshot.get("naming_preset_id") != naming_preset_id
                and row["stage"] in ("scan", "match", "preview")
            ):
                snapshot["naming_preset_id"] = naming_preset_id
                updates.append("snapshot = ?")
                values.append(json.dumps(snapshot, ensure_ascii=False))
            if updates:
                updates.append("updated_at = ?")
                values.append(_now())
                values.append(row["id"])
                conn.execute(
                    f"UPDATE runs SET {', '.join(updates)} WHERE id = ?", values
                )
                conn.commit()
                row = _run_row(conn, row["id"])
            return _run_from_row(row)  # type: ignore[arg-type]
        now = _now()
        run_id = f"run-{uuid.uuid4().hex[:12]}"
        snapshot = {"naming_preset_id": naming_preset_id} if naming_preset_id else {}
        conn.execute(
            "INSERT INTO runs (id, scan_id, stage, status, preset_id, groups, snapshot, created_at, updated_at) "
            "VALUES (?, ?, 'scan', 'active', ?, ?, ?, ?, ?)",
            (
                run_id,
                scan_id,
                preset_id,
                json.dumps(groups or [], ensure_ascii=False),
                json.dumps(snapshot, ensure_ascii=False),
                now,
                now,
            ),
        )
        conn.commit()
        row = _run_row(conn, run_id)
    return _run_from_row(row)  # type: ignore[arg-type]


def get_run(run_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = _run_row(conn, run_id)
    return _run_from_row(row) if row is not None else None


def run_for_scan(scan_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM runs WHERE scan_id = ? AND status = 'active' "
            "ORDER BY created_at DESC LIMIT 1",
            (scan_id,),
        ).fetchone()
    return _run_from_row(row) if row is not None else None


def current_run() -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM runs WHERE status = 'active' ORDER BY updated_at DESC LIMIT 1"
        ).fetchone()
    return _run_from_row(row) if row is not None else None


def update_run(
    run_id: str,
    stage: str | None = None,
    snapshot_patch: dict[str, Any] | None = None,
    preset_id: str | None = None,
    operation_id: str | None = None,
    status: str | None = None,
    event_source: str = "human",
    event_rule_id: str = "",
    actor: str = "",
) -> dict[str, Any] | None:
    """推进运行阶段。阶段只前进不后退，避免来回切页面把“上次停在哪”冲掉。"""
    with _connect() as conn:
        row = _run_row(conn, run_id)
        if row is None:
            return None
        current_stage = str(row["stage"] or "scan")
        next_stage = current_stage
        if stage in RUN_STAGES:
            if RUN_STAGES.index(stage) > RUN_STAGES.index(current_stage) or current_stage == "done":
                next_stage = stage if current_stage != "done" else current_stage
        try:
            snapshot = json.loads(row["snapshot"] or "{}")
        except (TypeError, ValueError):
            snapshot = {}
        if snapshot_patch:
            for key, value in snapshot_patch.items():
                snapshot[key] = value
        now = _now()
        fields = ["stage = ?", "snapshot = ?", "updated_at = ?"]
        values: list[Any] = [next_stage, json.dumps(snapshot, ensure_ascii=False), now]
        if preset_id is not None:
            fields.append("preset_id = ?")
            values.append(preset_id)
        if operation_id is not None:
            fields.append("operation_id = ?")
            values.append(operation_id)
        if status is not None:
            fields.append("status = ?")
            values.append(status)
        values.append(run_id)
        conn.execute(f"UPDATE runs SET {', '.join(fields)} WHERE id = ?", values)
        if stage in RUN_STAGES and next_stage != current_stage:
            append_run_event(
                run_id,
                "stage",
                f"阶段：{RUN_STAGE_LABELS.get(current_stage, current_stage)} → "
                f"{RUN_STAGE_LABELS.get(next_stage, next_stage)}",
                stage=next_stage,
                detail={"from": current_stage, "to": next_stage},
                source=event_source,
                rule_id=event_rule_id,
                actor=actor,
                scan_id=str(row["scan_id"] or ""),
                conn=conn,
            )
        conn.commit()
        row = _run_row(conn, run_id)
    return _run_from_row(row)  # type: ignore[arg-type]


def claim_run(run_id: str, owner: str, ttl_seconds: int = 3600) -> bool:
    """简单租约：同一时间只允许一个推进者。租约过期后其他人可以接手。"""
    now = _now()
    with _connect() as conn:
        cursor = conn.execute(
            "UPDATE runs SET lock_owner = ?, lock_expires_at = ?, updated_at = ? "
            "WHERE id = ? AND (lock_owner = '' OR lock_expires_at = '' "
            "OR lock_expires_at <= ? OR lock_owner = ?)",
            (owner, _run_deadline(ttl_seconds), now, run_id, now, owner),
        )
        conn.commit()
        return int(cursor.rowcount or 0) > 0


def release_run(run_id: str, owner: str = "") -> None:
    with _connect() as conn:
        if owner:
            conn.execute(
                "UPDATE runs SET lock_owner = '', lock_expires_at = '', updated_at = ? "
                "WHERE id = ? AND lock_owner = ?",
                (_now(), run_id, owner),
            )
        else:
            conn.execute(
                "UPDATE runs SET lock_owner = '', lock_expires_at = '', updated_at = ? WHERE id = ?",
                (_now(), run_id),
            )
        conn.commit()


def clear_run_locks() -> None:
    """进程刚启动时没有任何后台推进者，所有租约都是上次遗留的，直接清空。"""
    with _connect() as conn:
        conn.execute(
            "UPDATE runs SET lock_owner = '', lock_expires_at = '' WHERE lock_owner != ''"
        )
        conn.commit()


def _run_deadline(ttl_seconds: int) -> str:
    from datetime import timedelta

    return (datetime.now(timezone.utc) + timedelta(seconds=max(5, ttl_seconds))).isoformat()


# ---------------------------------------------------------------- 运行事件流水


RUN_EVENT_KIND_LABELS = {
    "stage": "阶段切换",
    "human": "人工确认",
    "rule": "规则自动",
    "ai": "AI 决策",
    "gate": "门槛检查",
    "authorization": "自动执行授权",
    "execute": "执行",
}


def _run_event_from_row(row: sqlite3.Row) -> dict[str, Any]:
    try:
        detail = json.loads(row["detail"] or "{}")
    except (TypeError, ValueError):
        detail = {}
    kind = str(row["kind"] or "")
    stage = str(row["stage"] or "")
    source = str(row["source"] or "")
    return {
        "id": int(row["id"]),
        "run_id": row["run_id"],
        "scan_id": row["scan_id"],
        "kind": kind,
        "kind_label": RUN_EVENT_KIND_LABELS.get(kind, kind),
        "stage": stage,
        "stage_label": RUN_STAGE_LABELS.get(stage, stage),
        "title": row["title"],
        "detail": detail if isinstance(detail, dict) else {},
        "source": source,
        "source_label": DECISION_SOURCE_LABELS.get(source, "未知"),
        "rule_id": row["rule_id"],
        "actor": row["actor"],
        "created_at": row["created_at"],
    }


def append_run_event(
    run_id: str,
    kind: str,
    title: str,
    *,
    stage: str = "",
    detail: dict[str, Any] | None = None,
    source: str = "human",
    rule_id: str = "",
    actor: str = "",
    scan_id: str = "",
    conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """追加一条运行事件。自增 id 就是时间顺序，按它回放即可还原这次运行。"""
    now = _now()
    payload = json.dumps(detail or {}, ensure_ascii=False)
    sql = (
        "INSERT INTO run_events (run_id, scan_id, kind, stage, title, detail, source, rule_id, "
        "actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
    )
    values = (run_id, scan_id, kind, stage, title, payload, source, rule_id, actor, now)
    if conn is None:
        with _connect() as own:
            cursor = own.execute(sql, values)
            own.commit()
    else:
        cursor = conn.execute(sql, values)
    return {
        "id": int(cursor.lastrowid or 0),
        "run_id": run_id,
        "scan_id": scan_id,
        "kind": kind,
        "kind_label": RUN_EVENT_KIND_LABELS.get(kind, kind),
        "stage": stage,
        "stage_label": RUN_STAGE_LABELS.get(stage, stage),
        "title": title,
        "detail": detail or {},
        "source": source,
        "source_label": DECISION_SOURCE_LABELS.get(source, "未知"),
        "rule_id": rule_id,
        "actor": actor,
        "created_at": now,
    }


def list_run_events(run_id: str, limit: int = 500) -> list[dict[str, Any]]:
    """按自增 id 正序返回，保证是这次运行真实发生的顺序。"""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM run_events WHERE run_id = ? ORDER BY id ASC LIMIT ?",
            (run_id, limit),
        ).fetchall()
    return [_run_event_from_row(row) for row in rows]


# ---------------------------------------------------------------- 待人工清单


def _pending_from_row(row: sqlite3.Row) -> dict[str, Any]:
    try:
        meta = json.loads(row["meta"] or "{}")
    except (TypeError, ValueError):
        meta = {}
    kind = str(row["kind"] or "")
    return {
        "id": row["id"],
        "run_id": row["run_id"],
        "scan_id": row["scan_id"],
        "kind": kind,
        "kind_label": PENDING_KIND_LABELS.get(kind, kind),
        "ref_type": row["ref_type"],
        "ref_id": row["ref_id"],
        "title": row["title"],
        "reason": row["reason"],
        "blocking": bool(row["blocking"]),
        "status": row["status"],
        "resolved_by": row["resolved_by"],
        "resolved_at": row["resolved_at"],
        "decision_source": row["decision_source"],
        "decision_source_label": DECISION_SOURCE_LABELS.get(
            str(row["decision_source"] or ""), "未知"
        ),
        "meta": meta if isinstance(meta, dict) else {},
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


PENDING_KIND_LABELS = {
    "unassigned": "未归属文件",
    "season": "季号未定",
    "conflict": "冲突未选",
    "special": "特典归属待确认",
    "preview_warning": "预览警告",
    "preview_error": "预览错误",
}


def list_pending_items(run_id: str, include_resolved: bool = False) -> list[dict[str, Any]]:
    with _connect() as conn:
        if include_resolved:
            rows = conn.execute(
                "SELECT * FROM pending_items WHERE run_id = ? ORDER BY created_at", (run_id,)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM pending_items WHERE run_id = ? AND status = 'open' "
                "ORDER BY blocking DESC, created_at",
                (run_id,),
            ).fetchall()
    return [_pending_from_row(row) for row in rows]


def pending_counts(run_id: str) -> dict[str, int]:
    with _connect() as conn:
        row = conn.execute(
            "SELECT "
            "  COALESCE(SUM(CASE WHEN status = 'open' THEN 1 ELSE 0 END), 0) AS open_cnt, "
            "  COALESCE(SUM(CASE WHEN status = 'resolved' THEN 1 ELSE 0 END), 0) AS resolved_cnt, "
            "  COALESCE(SUM(CASE WHEN status = 'open' AND blocking = 1 THEN 1 ELSE 0 END), 0) AS blocking_cnt "
            "FROM pending_items WHERE run_id = ?",
            (run_id,),
        ).fetchone()
    open_cnt = int(row["open_cnt"] if row else 0)
    resolved_cnt = int(row["resolved_cnt"] if row else 0)
    blocking_cnt = int(row["blocking_cnt"] if row else 0)
    return {
        "open": open_cnt,
        "resolved": resolved_cnt,
        "blocking": blocking_cnt,
        "total": open_cnt + resolved_cnt,
    }


def sync_pending_items(run_id: str, scan_id: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """用最新计算结果对齐清单：新问题加进来，已经处理掉的问题自动关闭。"""
    now = _now()
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM pending_items WHERE run_id = ?", (run_id,)).fetchall()
        existing = {(str(row["kind"]), str(row["ref_id"])): row for row in rows}
        seen: set[tuple[str, str]] = set()
        for item in items:
            kind = str(item.get("kind") or "")
            ref_id = str(item.get("ref_id") or "")
            if not kind or not ref_id:
                continue
            key = (kind, ref_id)
            seen.add(key)
            row = existing.get(key)
            meta = json.dumps(item.get("meta") or {}, ensure_ascii=False)
            if row is None:
                conn.execute(
                    "INSERT INTO pending_items (id, run_id, scan_id, kind, ref_type, ref_id, title, reason, "
                    "blocking, status, decision_source, meta, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, ?, ?)",
                    (
                        f"pd-{uuid.uuid4().hex[:12]}",
                        run_id,
                        scan_id,
                        kind,
                        str(item.get("ref_type") or ""),
                        ref_id,
                        str(item.get("title") or ""),
                        str(item.get("reason") or ""),
                        1 if item.get("blocking") else 0,
                        str(item.get("decision_source") or ""),
                        meta,
                        now,
                        now,
                    ),
                )
                continue
            conn.execute(
                "UPDATE pending_items SET scan_id = ?, ref_type = ?, title = ?, reason = ?, "
                "blocking = ?, status = 'open', resolved_by = '', resolved_at = '', "
                "decision_source = ?, meta = ?, updated_at = ? WHERE id = ?",
                (
                    scan_id,
                    str(item.get("ref_type") or ""),
                    str(item.get("title") or ""),
                    str(item.get("reason") or ""),
                    1 if item.get("blocking") else 0,
                    str(item.get("decision_source") or ""),
                    meta,
                    now,
                    row["id"],
                ),
            )
        for key, row in existing.items():
            if key in seen or str(row["status"]) != "open":
                continue
            conn.execute(
                "UPDATE pending_items SET status = 'resolved', resolved_by = ?, resolved_at = ?, "
                "updated_at = ? WHERE id = ?",
                ("系统自动", now, now, row["id"]),
            )
        conn.commit()
    return list_pending_items(run_id)


# ---------------------------------------------------------------- 决策来源


DECISION_SOURCE_LABELS = {
    "human": "人工确认",
    "rule": "规则自动",
    "ai": "AI 决策（预留）",
    "": "未知",
}

DECISION_KIND_LABELS = {
    "assign": "指派作品",
    "match": "TMDB 匹配",
    "rename": "手动改名",
    "season": "季号选择",
    "conflict": "冲突处理",
    "auto_authorize": "自动执行授权",
    "auto_execute": "自动执行",
    "advance": "推进运行",
}


def record_decision(
    scan_id: str,
    kind: str,
    ref_id: str,
    choice: str = "",
    source: str = "human",
    rule_id: str = "",
    note: str = "",
    operation_id: str = "",
    run_id: str = "",
) -> dict[str, Any]:
    """记一条“谁拍的板”。source 预留 ai，以后接 AI 只多一个取值，不改表结构。"""
    if source not in ("human", "rule", "ai"):
        source = "human"
    if not run_id:
        run = ensure_run(scan_id) if scan_id else None
        run_id = str((run or {}).get("id") or "")
    decision_id = f"dc-{uuid.uuid4().hex[:12]}"
    now = _now()
    with _connect() as conn:
        conn.execute(
            "INSERT INTO decisions (id, run_id, scan_id, operation_id, kind, ref_id, choice, source, rule_id, note, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                decision_id,
                run_id,
                scan_id,
                operation_id,
                kind,
                ref_id,
                choice,
                source,
                rule_id,
                note,
                now,
            ),
        )
        if run_id:
            append_run_event(
                run_id,
                source,
                f"{DECISION_KIND_LABELS.get(kind, kind)}（{DECISION_SOURCE_LABELS.get(source, '未知')}）",
                detail={
                    "kind": kind,
                    "ref_id": ref_id,
                    "choice": choice,
                    "operation_id": operation_id,
                    "note": note,
                },
                source=source,
                rule_id=rule_id,
                scan_id=scan_id,
                conn=conn,
            )
        conn.commit()
    return {
        "id": decision_id,
        "run_id": run_id,
        "scan_id": scan_id,
        "operation_id": operation_id,
        "kind": kind,
        "ref_id": ref_id,
        "choice": choice,
        "source": source,
        "source_label": DECISION_SOURCE_LABELS.get(source, "未知"),
        "rule_id": rule_id,
        "note": note,
        "created_at": now,
    }


def list_decisions(scan_id: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
    with _connect() as conn:
        if scan_id:
            rows = conn.execute(
                "SELECT * FROM decisions WHERE scan_id = ? ORDER BY created_at DESC LIMIT ?",
                (scan_id, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM decisions ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
    result = []
    for row in rows:
        data = dict(row)
        data["source_label"] = DECISION_SOURCE_LABELS.get(str(row["source"] or ""), "未知")
        result.append(data)
    return result


def update_operation_item_decision(
    operation_id: str, seq: int, source: str, rule_id: str = "", decided_at: str = ""
) -> None:
    with _connect() as conn:
        conn.execute(
            "UPDATE operation_items SET decision_source = ?, rule_id = ?, decided_at = ? "
            "WHERE operation_id = ? AND seq = ?",
            (source, rule_id, decided_at or _now(), operation_id, seq),
        )
        conn.commit()


def operation_decision_counts(operation_id: str) -> dict[str, int]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT decision_source, COUNT(*) AS total FROM operation_items "
            "WHERE operation_id = ? GROUP BY decision_source",
            (operation_id,),
        ).fetchall()
    counts = {"human": 0, "rule": 0, "ai": 0, "unknown": 0}
    for row in rows:
        key = str(row["decision_source"] or "")
        if key in counts:
            counts[key] += int(row["total"])
        else:
            counts["unknown"] += int(row["total"])
    return counts


# ---------------------------------------------------------------- 自动执行授权


AUTO_AUTH_STATUS_LABELS = {
    "granted": "已授权",
    "consumed": "已使用",
    "revoked": "已撤销",
}


def _auto_auth_from_row(row: sqlite3.Row) -> dict[str, Any]:
    status = str(row["status"] or "")
    return {
        "id": row["id"],
        "run_id": row["run_id"],
        "scan_id": row["scan_id"],
        "operation_id": row["operation_id"],
        "confirmed_by": row["confirmed_by"],
        "risk_version": row["risk_version"],
        "risk_text": row["risk_text"],
        "gate_checked_at": row["gate_checked_at"],
        "status": status,
        "status_label": AUTO_AUTH_STATUS_LABELS.get(status, status),
        "created_at": row["created_at"],
        "consumed_at": row["consumed_at"],
    }


def create_auto_authorization(
    *,
    run_id: str,
    scan_id: str = "",
    confirmed_by: str,
    risk_version: str,
    risk_text: str = "",
    gate_checked_at: str = "",
) -> dict[str, Any]:
    """每次自动执行单独生成一条授权；确认人、时间、风险文案版本、运行编号都留档。"""
    name = str(confirmed_by or "").strip()
    if not name:
        raise ValueError("必须填写确认人")
    if not str(run_id or "").strip():
        raise ValueError("授权必须绑定到一次运行")
    auth_id = f"au-{uuid.uuid4().hex[:12]}"
    now = _now()
    with _connect() as conn:
        conn.execute(
            "INSERT INTO auto_authorizations "
            "(id, run_id, scan_id, confirmed_by, risk_version, risk_text, gate_checked_at, "
            "status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'granted', ?)",
            (auth_id, run_id, scan_id, name, risk_version, risk_text, gate_checked_at, now),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM auto_authorizations WHERE id = ?", (auth_id,)
        ).fetchone()
    return _auto_auth_from_row(row)  # type: ignore[arg-type]


def get_auto_authorization(auth_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM auto_authorizations WHERE id = ?", (auth_id,)
        ).fetchone()
    return _auto_auth_from_row(row) if row is not None else None


def list_auto_authorizations(run_id: str, limit: int = 50) -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM auto_authorizations WHERE run_id = ? ORDER BY created_at DESC LIMIT ?",
            (run_id, limit),
        ).fetchall()
    return [_auto_auth_from_row(row) for row in rows]


def latest_granted_authorization(run_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM auto_authorizations WHERE run_id = ? AND status = 'granted' "
            "ORDER BY created_at DESC LIMIT 1",
            (run_id,),
        ).fetchone()
    return _auto_auth_from_row(row) if row is not None else None


def consume_auto_authorization(auth_id: str) -> bool:
    """原子消费：同一授权只能放行一次自动执行。"""
    with _connect() as conn:
        cursor = conn.execute(
            "UPDATE auto_authorizations SET status = 'consumed', consumed_at = ? "
            "WHERE id = ? AND status = 'granted'",
            (_now(), auth_id),
        )
        conn.commit()
        return int(cursor.rowcount or 0) > 0


def restore_auto_authorization(auth_id: str) -> None:
    """执行没有真正启动（例如预检要求确认）时，把刚消费的授权退回可用状态。"""
    with _connect() as conn:
        conn.execute(
            "UPDATE auto_authorizations SET status = 'granted', consumed_at = '' "
            "WHERE id = ? AND status = 'consumed'",
            (auth_id,),
        )
        conn.commit()


def attach_auto_authorization_operation(auth_id: str, operation_id: str) -> None:
    with _connect() as conn:
        conn.execute(
            "UPDATE auto_authorizations SET operation_id = ? WHERE id = ?",
            (operation_id, auth_id),
        )
        conn.commit()
