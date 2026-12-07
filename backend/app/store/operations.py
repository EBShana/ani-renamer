"""执行记录（operations）与执行明细（operation_items）的 SQLite 持久化。"""

from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any

from .db import _connect, _now

def latest_operation_for_scan(scan_id: str) -> dict[str, Any] | None:
    """轻量核对时取这个扫描最近一次执行记录，用来判断文件是不是已经移动到目标。"""
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM operations WHERE scan_id = ? AND kind = 'execute' "
            "ORDER BY created_at DESC LIMIT 1",
            (scan_id,),
        ).fetchone()
        if row is None:
            return None
        items = _operation_items(conn, row["id"])
    return _operation_from_row(row, items)


def _operation_from_row(row: sqlite3.Row, items: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    try:
        summary = json.loads(row["summary"] or "{}")
    except (TypeError, ValueError):
        summary = {}
    data: dict[str, Any] = {
        "id": row["id"],
        "scan_id": row["scan_id"],
        "preset_id": row["preset_id"],
        "preset_name": row["preset_name"],
        "kind": row["kind"],
        "dry_run": bool(row["dry_run"]),
        "status": row["status"],
        "summary": summary,
        "created_at": row["created_at"],
        "undone_at": row["undone_at"],
        "total_items": row["total_items"] if "total_items" in row.keys() else 0,
        "processed_items": row["processed_items"] if "processed_items" in row.keys() else 0,
        "current_item": row["current_item"] if "current_item" in row.keys() else "",
        "batch_index": row["batch_index"] if "batch_index" in row.keys() else 0,
        "batch_count": row["batch_count"] if "batch_count" in row.keys() else 0,
    }
    if items is not None:
        data["items"] = items
    return data


def _operation_items(conn: sqlite3.Connection, operation_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM operation_items WHERE operation_id = ? ORDER BY seq",
        (operation_id,),
    ).fetchall()
    return [_item_dict(row) for row in rows]


def _item_dict(row: sqlite3.Row) -> dict[str, Any]:
    keys = row.keys()
    return {
        "seq": row["seq"],
        "group_id": row["group_id"],
        "file_id": row["file_id"],
        "category": row["category"],
        "original_path": row["original_path"],
        "target_path": row["target_path"],
        "status": row["status"],
        "message": row["message"],
        "choice": row["choice"] if "choice" in keys else "",
        "decision_source": row["decision_source"] if "decision_source" in keys else "",
        "rule_id": row["rule_id"] if "rule_id" in keys else "",
        "decided_at": row["decided_at"] if "decided_at" in keys else "",
    }


def save_operation(
    scan_id: str | None,
    preset_id: str | None,
    preset_name: str,
    kind: str,
    summary: dict[str, Any],
    items: list[dict[str, Any]],
    dry_run: bool = False,
) -> dict[str, Any]:
    """记录一次执行 / 撤销，返回带明细的完整记录。"""
    operation_id = f"op-{uuid.uuid4().hex[:12]}"
    now = _now()
    with _connect() as conn:
        conn.execute(
            "INSERT INTO operations (id, scan_id, preset_id, preset_name, kind, dry_run, status, summary, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 'done', ?, ?)",
            (
                operation_id,
                scan_id,
                preset_id,
                preset_name,
                kind,
                1 if dry_run else 0,
                json.dumps(summary, ensure_ascii=False),
                now,
            ),
        )
        conn.executemany(
            "INSERT INTO operation_items (operation_id, seq, group_id, file_id, category, original_path, target_path, status, message, decision_source, rule_id, decided_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    operation_id,
                    seq,
                    item.get("group_id"),
                    item.get("file_id"),
                    item.get("category"),
                    item.get("original_path", ""),
                    item.get("target_path", ""),
                    item.get("status", "skipped"),
                    item.get("message", ""),
                    item.get("decision_source", ""),
                    item.get("rule_id", ""),
                    item.get("decided_at", ""),
                )
                for seq, item in enumerate(items, start=1)
            ],
        )
        conn.commit()
    return get_operation(operation_id)  # type: ignore[return-value]


def _decision_map(conn: sqlite3.Connection, scan_id: str | None) -> dict[str, dict[str, Any]]:
    """同一次扫描里，按 ref_id 取最新的一条决策，供执行条目继承来源。"""
    if not scan_id:
        return {}
    rows = conn.execute(
        "SELECT * FROM decisions WHERE scan_id = ? ORDER BY created_at", (scan_id,)
    ).fetchall()
    result: dict[str, dict[str, Any]] = {}
    for row in rows:
        result[str(row["ref_id"])] = dict(row)
    return result


def create_pending_operation(
    scan_id: str | None,
    preset_id: str | None,
    preset_name: str,
    summary: dict[str, Any],
    items: list[dict[str, Any]],
    status: str = "queued",
    batch_count: int = 0,
) -> str:
    """执行开始前先落库：整份执行计划和每一条目都写入，之后边执行边更新。"""
    operation_id = f"op-{uuid.uuid4().hex[:12]}"
    now = _now()
    with _connect() as conn:
        conn.execute(
            "INSERT INTO operations (id, scan_id, preset_id, preset_name, kind, dry_run, status, summary, created_at, total_items, processed_items, current_item, batch_index, batch_count) "
            "VALUES (?, ?, ?, ?, 'execute', 0, ?, ?, ?, ?, 0, '', 0, ?)",
            (
                operation_id,
                scan_id,
                preset_id,
                preset_name,
                status,
                json.dumps(summary, ensure_ascii=False),
                now,
                len(items),
                batch_count,
            ),
        )
        decisions = _decision_map(conn, scan_id)
        batch_rows = []
        for seq, item in enumerate(items, start=1):
            decision = decisions.get(str(item.get("file_id") or ""))
            batch_rows.append(
                (
                    operation_id,
                    seq,
                    item.get("group_id"),
                    item.get("file_id"),
                    item.get("category"),
                    item.get("original_path", ""),
                    item.get("target_path", ""),
                    item.get("status", "planned"),
                    item.get("message", ""),
                    item.get("decision_source") or (decision or {}).get("source", ""),
                    item.get("rule_id") or (decision or {}).get("rule_id", ""),
                    item.get("decided_at") or (decision or {}).get("created_at", ""),
                )
            )
        conn.executemany(
            "INSERT INTO operation_items (operation_id, seq, group_id, file_id, category, original_path, target_path, status, message, decision_source, rule_id, decided_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            batch_rows,
        )
        conn.commit()
    return operation_id


def update_operation_item(
    operation_id: str,
    seq: int,
    status: str,
    target_path: str,
    message: str = "",
    choice: str | None = None,
) -> None:
    """执行过程中逐行落库，保证中断后还能续跑。"""
    with _connect() as conn:
        if choice is None:
            conn.execute(
                "UPDATE operation_items SET status = ?, target_path = ?, message = ? "
                "WHERE operation_id = ? AND seq = ?",
                (status, target_path, message, operation_id, seq),
            )
        else:
            conn.execute(
                "UPDATE operation_items SET status = ?, target_path = ?, message = ?, choice = ? "
                "WHERE operation_id = ? AND seq = ?",
                (status, target_path, message, choice, operation_id, seq),
            )
        conn.commit()


def update_operation_item_progress(
    operation_id: str,
    seq: int,
    status: str,
    target_path: str,
    message: str,
    processed: int,
    current_item: str,
    batch_index: int,
    conn: sqlite3.Connection | None = None,
) -> None:
    """一条目执行完：条目状态和整体进度放在同一次提交里。

    之前每个文件要提交三次（执行前进度、条目状态、执行后进度），
    在 Windows 挂载盘上每次提交都会 fsync，等于每个文件多花两份冤枉时间。
    传入 conn 时复用同一个连接（执行线程用一条连接跑完整批，省掉反复开关库的开销）。
    """

    def write(connection: sqlite3.Connection) -> None:
        connection.execute(
            "UPDATE operation_items SET status = ?, target_path = ?, message = ? "
            "WHERE operation_id = ? AND seq = ?",
            (status, target_path, message, operation_id, seq),
        )
        connection.execute(
            "UPDATE operations SET processed_items = ?, current_item = ?, batch_index = ? WHERE id = ?",
            (processed, current_item, batch_index, operation_id),
        )
        connection.commit()

    if conn is not None:
        write(conn)
        return
    with _connect() as own:
        write(own)


def insert_operation_items(operation_id: str, items: list[dict[str, Any]]) -> list[int]:
    """冲突解决时把文件夹合并展开成逐文件条目，接在已有编号后面。"""
    if not items:
        return []
    with _connect() as conn:
        row = conn.execute(
            "SELECT MAX(seq) AS last FROM operation_items WHERE operation_id = ?",
            (operation_id,),
        ).fetchone()
        next_seq = int((row["last"] if row and row["last"] is not None else 0) + 1)
        seqs = list(range(next_seq, next_seq + len(items)))
        conn.executemany(
            "INSERT INTO operation_items (operation_id, seq, group_id, file_id, category, original_path, target_path, status, message, choice, decision_source, rule_id, decided_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    operation_id,
                    seq,
                    item.get("group_id"),
                    item.get("file_id"),
                    item.get("category"),
                    item.get("original_path", ""),
                    item.get("target_path", ""),
                    item.get("status", "planned"),
                    item.get("message", ""),
                    item.get("choice", ""),
                    item.get("decision_source", ""),
                    item.get("rule_id", ""),
                    item.get("decided_at", ""),
                )
                for seq, item in zip(seqs, items)
            ],
        )
        conn.execute(
            "UPDATE operations SET total_items = total_items + ? WHERE id = ?",
            (len(items), operation_id),
        )
        conn.commit()
    return seqs


def update_operation_summary(operation_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    """在保留原有摘要的前提下追加信息（例如冲突解决的统计）。"""
    with _connect() as conn:
        row = conn.execute(
            "SELECT summary FROM operations WHERE id = ?", (operation_id,)
        ).fetchone()
        try:
            summary = json.loads((row["summary"] if row else "") or "{}")
        except (TypeError, ValueError):
            summary = {}
        summary.update(patch)
        conn.execute(
            "UPDATE operations SET summary = ? WHERE id = ?",
            (json.dumps(summary, ensure_ascii=False), operation_id),
        )
        conn.commit()
    return summary


def operation_conflict_items(operation_id: str) -> list[dict[str, Any]]:
    """取还没处理的冲突条目（第一轮执行结束后统一展示）。"""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM operation_items WHERE operation_id = ? AND status = 'conflict' ORDER BY seq",
            (operation_id,),
        ).fetchall()
    return [_item_dict(row) for row in rows]


def finalize_operation(operation_id: str, status: str, summary: dict[str, Any] | None = None) -> None:
    with _connect() as conn:
        if summary is None:
            conn.execute("UPDATE operations SET status = ? WHERE id = ?", (status, operation_id))
        else:
            conn.execute(
                "UPDATE operations SET status = ?, summary = ? WHERE id = ?",
                (status, json.dumps(summary, ensure_ascii=False), operation_id),
            )
        conn.commit()


def get_operation(operation_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM operations WHERE id = ?", (operation_id,)
        ).fetchone()
        if row is None:
            return None
        items = _operation_items(conn, operation_id)
    return _operation_from_row(row, items)


FINAL_ITEM_STATUS = ("done", "skipped", "failed", "conflict", "merged")


def operation_item_counts(operation_id: str) -> dict[str, int]:
    """统计各状态条目数量（进度条使用，不返回明细）。"""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT status, COUNT(*) AS total FROM operation_items WHERE operation_id = ? GROUP BY status",
            (operation_id,),
        ).fetchall()
    counts = {"done": 0, "skipped": 0, "failed": 0, "conflict": 0, "planned": 0, "merged": 0}
    for row in rows:
        counts[str(row["status"])] = int(row["total"])
    counts["total"] = sum(counts.values())
    counts["processed"] = sum(counts[status] for status in FINAL_ITEM_STATUS)
    return counts


def _item_counts_from_conn(conn: sqlite3.Connection, operation_id: str) -> dict[str, int]:
    rows = conn.execute(
        "SELECT status, COUNT(*) AS total FROM operation_items WHERE operation_id = ? GROUP BY status",
        (operation_id,),
    ).fetchall()
    counts = {"done": 0, "skipped": 0, "failed": 0, "conflict": 0, "planned": 0, "merged": 0}
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + int(row["total"])
    counts["total"] = sum(counts.values())
    counts["processed"] = counts["total"] - counts["planned"]
    return counts


def get_operation_progress(operation_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM operations WHERE id = ?", (operation_id,)
        ).fetchone()
        if row is None:
            return None
        counts = _item_counts_from_conn(conn, operation_id)
    try:
        summary = json.loads(row["summary"] or "{}")
    except ValueError:
        summary = {}
    return {
        "operation_id": operation_id,
        "status": row["status"],
        "total": counts["total"],
        "processed": counts["processed"],
        "done": counts["done"],
        "skipped": counts["skipped"],
        "failed": counts["failed"],
        "conflict": counts["conflict"],
        "planned": counts["planned"],
        "merged": counts["merged"],
        "current_item": row["current_item"],
        "batch_index": row["batch_index"],
        "batch_count": row["batch_count"],
        "summary": summary,
    }


def set_operation_status(operation_id: str, status: str) -> None:
    with _connect() as conn:
        conn.execute("UPDATE operations SET status = ? WHERE id = ?", (status, operation_id))
        conn.commit()


def update_operation_progress(
    operation_id: str,
    processed: int,
    current_item: str,
    batch_index: int,
) -> None:
    with _connect() as conn:
        conn.execute(
            "UPDATE operations SET processed_items = ?, current_item = ?, batch_index = ? WHERE id = ?",
            (processed, current_item, batch_index, operation_id),
        )
        conn.commit()


def set_operation_batches(operation_id: str, batch_count: int) -> None:
    """续跑 / 继续时按剩余条目重新计算批次，批号从 1 开始显示。"""
    with _connect() as conn:
        conn.execute(
            "UPDATE operations SET batch_count = ?, batch_index = 0 WHERE id = ?",
            (batch_count, operation_id),
        )
        conn.commit()


def reset_operation_items(operation_id: str) -> int:
    """续跑前把未完成条目重置为 planned；已完成 / 已跳过的编号保持锁定。"""
    with _connect() as conn:
        cursor = conn.execute(
            "UPDATE operation_items SET status = 'planned' "
            "WHERE operation_id = ? AND status IN ('failed', 'conflict', 'planned')",
            (operation_id,),
        )
        conn.commit()
        return int(cursor.rowcount or 0)


def pending_operation_items(operation_id: str, limit: int | None = None) -> list[dict[str, Any]]:
    """续跑 / 继续时只取还未完成的条目；传入 limit 时只取前 N 条。"""
    with _connect() as conn:
        if limit is not None and limit > 0:
            rows = conn.execute(
                "SELECT * FROM operation_items WHERE operation_id = ? AND status = 'planned' ORDER BY seq LIMIT ?",
                (operation_id, int(limit)),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM operation_items WHERE operation_id = ? AND status = 'planned' ORDER BY seq",
                (operation_id,),
            ).fetchall()
    return [
        {
            "seq": row["seq"],
            "group_id": row["group_id"],
            "file_id": row["file_id"],
            "category": row["category"],
            "original_path": row["original_path"],
            "target_path": row["target_path"],
            "status": row["status"],
            "message": row["message"],
            "choice": row["choice"] if "choice" in row.keys() else "",
        }
        for row in rows
    ]


def mark_interrupted_operations() -> int:
    """容器重启后，内存里的后台任务已经消失，把未完成状态改成“已中断”。"""
    with _connect() as conn:
        cursor = conn.execute(
            "UPDATE operations SET status = 'interrupted', current_item = '' "
            "WHERE status IN ('queued', 'running', 'paused')"
        )
        conn.commit()
        return int(cursor.rowcount or 0)


ACTIVE_STATUSES = ("queued", "running", "paused")


def active_operation() -> dict[str, Any] | None:
    """当前占用执行通道的任务（排队中 / 执行中 / 已暂停）。"""
    placeholders = ", ".join("?" for _ in ACTIVE_STATUSES)
    with _connect() as conn:
        row = conn.execute(
            f"SELECT * FROM operations WHERE status IN ({placeholders}) "
            "ORDER BY created_at DESC LIMIT 1",
            ACTIVE_STATUSES,
        ).fetchone()
    return _operation_from_row(row) if row is not None else None


def operation_done_items(operation_id: str) -> list[dict[str, Any]]:
    """已完成条目，用于执行结束后的空目录清理。"""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM operation_items WHERE operation_id = ? AND status = 'done' ORDER BY seq",
            (operation_id,),
        ).fetchall()
    return [
        {
            "seq": row["seq"],
            "group_id": row["group_id"],
            "category": row["category"],
            "original_path": row["original_path"],
            "target_path": row["target_path"],
        }
        for row in rows
    ]


def list_operations(limit: int = 20) -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM operations ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
        op_ids = [row["id"] for row in rows]
        decision_rows = []
        if op_ids:
            placeholders = ", ".join("?" for _ in op_ids)
            decision_rows = conn.execute(
                f"SELECT operation_id, decision_source, COUNT(*) AS total FROM operation_items "
                f"WHERE operation_id IN ({placeholders}) GROUP BY operation_id, decision_source",
                op_ids,
            ).fetchall()
    decisions: dict[str, dict[str, int]] = {}
    counts: dict[str, int] = {}
    for item in decision_rows:
        op_id = item["operation_id"]
        total = int(item["total"])
        counts[op_id] = counts.get(op_id, 0) + total
        bucket = decisions.setdefault(op_id, {"human": 0, "rule": 0, "ai": 0, "unknown": 0})
        key = str(item["decision_source"] or "")
        if key in bucket:
            bucket[key] += total
        else:
            bucket["unknown"] += total
    operations = []
    for row in rows:
        data = _operation_from_row(row)
        data["item_count"] = counts.get(row["id"], 0)
        data["decision_counts"] = decisions.get(
            row["id"], {"human": 0, "rule": 0, "ai": 0, "unknown": 0}
        )
        operations.append(data)
    return operations


def mark_operation_status(operation_id: str, status: str) -> None:
    with _connect() as conn:
        conn.execute(
            "UPDATE operations SET status = ?, undone_at = ? WHERE id = ?",
            (status, _now() if status == "undone" else None, operation_id),
        )
        conn.commit()
