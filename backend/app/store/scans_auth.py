"""登录会话（auth_sessions）与扫描会话（scans）的 SQLite 持久化与保留期清理。"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any

from .db import _connect, _now

# 扫描结果持久化：只保留最近若干次，避免 SQLite 无限膨胀。
SCAN_KEEP_LATEST = 10
SCAN_TTL_DAYS = 14

def create_session(token_hash: str, expires_at: str) -> None:
    """登录成功后保存会话（只存 token 的哈希，不存原文）。"""
    now = _now()
    with _connect() as conn:
        conn.execute(
            "insert or replace into auth_sessions (token_hash, created_at, expires_at) values (?, ?, ?)",
            (token_hash, now, expires_at),
        )
        conn.commit()


def session_is_valid(token_hash: str) -> bool:
    if not token_hash:
        return False
    now = _now()
    with _connect() as conn:
        row = conn.execute(
            "select expires_at from auth_sessions where token_hash = ?", (token_hash,)
        ).fetchone()
        if row is None:
            return False
        return str(row["expires_at"]) > now


def delete_session(token_hash: str) -> None:
    if not token_hash:
        return
    with _connect() as conn:
        conn.execute("delete from auth_sessions where token_hash = ?", (token_hash,))
        conn.commit()


def delete_all_sessions() -> None:
    with _connect() as conn:
        conn.execute("delete from auth_sessions")
        conn.commit()


def cleanup_expired_sessions() -> None:
    now = _now()
    with _connect() as conn:
        conn.execute("delete from auth_sessions where expires_at <= ?", (now,))
        conn.commit()


def _scan_for_storage(payload: dict[str, Any]) -> dict[str, Any]:
    """只存必要内容：去掉每个文件的临时核对结果，其余字段扫描恢复时都要用到。"""
    data = dict(payload)
    data.pop("restored", None)
    data.pop("restored_at", None)
    files: list[dict[str, Any]] = []
    for row in data.get("files") or []:
        if not isinstance(row, dict):
            continue
        item = dict(row)
        item.pop("check", None)
        files.append(item)
    data["files"] = files
    return data


def _cleanup_scan_records_in_conn(conn: sqlite3.Connection) -> None:
    """清理旧扫描：超过保留次数或超过有效期的记录直接删掉。"""
    from datetime import timedelta

    conn.execute(
        "DELETE FROM scans WHERE scan_id IN ("
        "  SELECT scan_id FROM scans ORDER BY created_at DESC LIMIT -1 OFFSET ?"
        ")",
        (SCAN_KEEP_LATEST,),
    )
    expired = (datetime.now(timezone.utc) - timedelta(days=SCAN_TTL_DAYS)).isoformat()
    conn.execute("DELETE FROM scans WHERE created_at < ?", (expired,))


def _cleanup_scan_records() -> None:
    with _connect() as conn:
        _cleanup_scan_records_in_conn(conn)
        conn.commit()


def save_scan_record(payload: dict[str, Any]) -> None:
    """把扫描会话写入 SQLite；容器重启后可以接着用。"""
    scan_id = str(payload.get("scan_id") or "")
    if not scan_id:
        return
    data = _scan_for_storage(payload)
    now = _now()
    created_at = str(payload.get("created_at") or now)
    with _connect() as conn:
        conn.execute(
            "INSERT INTO scans (scan_id, created_at, updated_at, file_count, data) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(scan_id) DO UPDATE SET "
            "data = excluded.data, updated_at = excluded.updated_at, file_count = excluded.file_count",
            (scan_id, created_at, now, len(data.get("files") or []), json.dumps(data, ensure_ascii=False)),
        )
        _cleanup_scan_records_in_conn(conn)
        conn.commit()


def load_scan_record(scan_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute("SELECT data FROM scans WHERE scan_id = ?", (scan_id,)).fetchone()
    if row is None:
        return None
    try:
        data = json.loads(row["data"])
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def delete_scan_record(scan_id: str) -> bool:
    with _connect() as conn:
        cursor = conn.execute("DELETE FROM scans WHERE scan_id = ?", (scan_id,))
        conn.commit()
        return bool(cursor.rowcount)


def list_scan_records(limit: int = 20) -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT scan_id, created_at, updated_at, file_count FROM scans "
            "ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]
