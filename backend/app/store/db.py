"""SQLite 连接管理、表结构定义与 JSON 配置文件原子读写。"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..config import CONFIG_DIR, DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS operations (
    id TEXT PRIMARY KEY,
    scan_id TEXT,
    preset_id TEXT,
    preset_name TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'execute',
    dry_run INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'done',
    summary TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    undone_at TEXT,
    total_items INTEGER NOT NULL DEFAULT 0,
    processed_items INTEGER NOT NULL DEFAULT 0,
    current_item TEXT NOT NULL DEFAULT '',
    batch_index INTEGER NOT NULL DEFAULT 0,
    batch_count INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS operation_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    operation_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    group_id TEXT,
    file_id TEXT,
    category TEXT,
    original_path TEXT NOT NULL,
    target_path TEXT NOT NULL,
    status TEXT NOT NULL,
    message TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS scans (
    scan_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    file_count INTEGER NOT NULL DEFAULT 0,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_sessions (
    token_hash TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    scan_id TEXT NOT NULL DEFAULT '',
    stage TEXT NOT NULL DEFAULT 'scan',
    status TEXT NOT NULL DEFAULT 'active',
    preset_id TEXT,
    operation_id TEXT,
    groups TEXT NOT NULL DEFAULT '[]',
    snapshot TEXT NOT NULL DEFAULT '{}',
    lock_owner TEXT NOT NULL DEFAULT '',
    lock_expires_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_runs_scan ON runs(scan_id);
CREATE TABLE IF NOT EXISTS pending_items (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    scan_id TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL,
    ref_type TEXT NOT NULL DEFAULT '',
    ref_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    blocking INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'open',
    resolved_by TEXT NOT NULL DEFAULT '',
    resolved_at TEXT NOT NULL DEFAULT '',
    decision_source TEXT NOT NULL DEFAULT '',
    meta TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(run_id, kind, ref_id)
);
CREATE INDEX IF NOT EXISTS idx_pending_run ON pending_items(run_id, status);
CREATE TABLE IF NOT EXISTS decisions (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL DEFAULT '',
    scan_id TEXT NOT NULL DEFAULT '',
    operation_id TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT '',
    ref_id TEXT NOT NULL DEFAULT '',
    choice TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'human',
    rule_id TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_decisions_scan ON decisions(scan_id);
CREATE TABLE IF NOT EXISTS auto_authorizations (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    scan_id TEXT NOT NULL DEFAULT '',
    operation_id TEXT NOT NULL DEFAULT '',
    confirmed_by TEXT NOT NULL,
    risk_version TEXT NOT NULL,
    risk_text TEXT NOT NULL DEFAULT '',
    gate_checked_at TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'granted',
    created_at TEXT NOT NULL,
    consumed_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_auto_auth_run ON auto_authorizations(run_id, status);
CREATE TABLE IF NOT EXISTS run_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    scan_id TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT '',
    stage TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '{}',
    source TEXT NOT NULL DEFAULT 'human',
    rule_id TEXT NOT NULL DEFAULT '',
    actor TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_run_events_run ON run_events(run_id, id);
CREATE INDEX IF NOT EXISTS idx_operation_items_op_seq ON operation_items(operation_id, seq);
CREATE INDEX IF NOT EXISTS idx_operation_items_op_status ON operation_items(operation_id, status, seq);
CREATE INDEX IF NOT EXISTS idx_operations_scan_kind ON operations(scan_id, kind, created_at);
CREATE INDEX IF NOT EXISTS idx_operations_status_created ON operations(status, created_at);
CREATE INDEX IF NOT EXISTS idx_runs_status_updated ON runs(status, updated_at);
CREATE INDEX IF NOT EXISTS idx_scans_created ON scans(created_at);
CREATE TABLE IF NOT EXISTS integration_jobs (
    id TEXT PRIMARY KEY,
    external_ref TEXT NOT NULL DEFAULT '',
    source_path TEXT NOT NULL DEFAULT '',
    id_type TEXT NOT NULL DEFAULT 'tmdb',
    work_id TEXT NOT NULL DEFAULT '',
    tmdb_id INTEGER,
    bangumi_id INTEGER,
    work_title TEXT NOT NULL DEFAULT '',
    media_type TEXT NOT NULL DEFAULT 'tv',
    season INTEGER,
    transfer_mode TEXT NOT NULL DEFAULT 'move',
    scrape INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'queued',
    scan_id TEXT NOT NULL DEFAULT '',
    operation_id TEXT NOT NULL DEFAULT '',
    message TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_integration_jobs_created ON integration_jobs(created_at);
"""

PRESETS_FILE = CONFIG_DIR / "presets.json"
RULES_FILE = CONFIG_DIR / "rules.json"
GROUPS_FILE = CONFIG_DIR / "groups.json"
ASSIGNMENTS_FILE = CONFIG_DIR / "assignments.json"
ALIASES_FILE = CONFIG_DIR / "aliases.json"
SPECIAL_MEMORY_FILE = CONFIG_DIR / "special_memory.json"
SPECIAL_MEMORY_VERSION = 1
PATTERN_CACHE_FILE = CONFIG_DIR / "pattern_cache.json"
PATTERN_CACHE_VERSION = 1
PATTERN_DECISIONS_FILE = CONFIG_DIR / "pattern_decisions.json"
PATTERN_DECISIONS_VERSION = 1

_LOCK = threading.RLock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _open_raw_connection(*, enable_wal: bool = False) -> sqlite3.Connection:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    # 配置目录常常位于 Windows 挂载盘上：默认的 rollback journal + FULL 同步
    # 每次提交要两次 fsync（实测约 16ms）。WAL + NORMAL 把每次提交降到约 2ms，
    # WAL 模式持久化在库文件头里，只需在初始化时设置一次，避免每次打开连接都重复切模式。
    try:
        conn.execute("PRAGMA busy_timeout = 15000")
        if enable_wal:
            conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
    except sqlite3.DatabaseError:
        pass
    return conn


@contextlib.contextmanager
def _connect():
    """自动提交/回滚并在退出时关闭连接，避免长驻连接拖慢 WAL checkpoint。"""
    conn = _open_raw_connection()
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def _read_json(path: Path) -> Any:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_json(path: Path, data: Any) -> None:
    """先写临时文件再替换，避免写一半断电把配置写坏。"""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


def _repair_text(value: str) -> str:
    """修复历史版本里被错误二次编码的中文（如“特典”变成 Ã§...）。"""
    if not value or not any("\u00c0" <= ch <= "\u00ff" for ch in value):
        return value
    try:
        return value.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return value


def open_connection() -> sqlite3.Connection:
    """后台执行线程复用的长连接（每个文件都新建连接在挂载盘上很贵）。"""
    return _open_raw_connection()


def _legacy_rows(table: str) -> list[dict[str, Any]]:
    """读取旧版本数据库里的配置，用于一次性迁移到 JSON 文件。"""
    with _connect() as conn:
        exists = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
        ).fetchone()
        if not exists:
            return []
        return [dict(row) for row in conn.execute(f"SELECT * FROM {table}").fetchall()]
