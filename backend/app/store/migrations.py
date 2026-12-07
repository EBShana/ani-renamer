"""SQLite 初始化与一次性历史数据迁移。"""

from __future__ import annotations

from ..config import CONFIG_FILE, load_settings, save_settings, setting_values_from_preset_options
from .db import (
    PRESETS_FILE,
    SCHEMA,
    _LOCK,
    _connect,
    _legacy_rows,
    _now,
    _open_raw_connection,
    _read_json,
    _write_json,
)
from .groups import _ensure_groups
from .memory import _ensure_aliases, _ensure_assignments
from .presets import (
    _ensure_presets,
    get_default_naming_preset,
    get_default_workflow_preset,
)
from .rules import _ensure_rules

def _migrate_keep_empty_dirs() -> None:
    """旧版本默认保留空目录，改为默认清理，避免源文件夹残留。"""
    with _connect() as conn:
        migrated = conn.execute(
            "SELECT value FROM meta WHERE key = ?", ("keep_empty_dirs_off_v1",)
        ).fetchone()
        if migrated is not None:
            return
        conn.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            ("keep_empty_dirs_off_v1", _now()),
        )
        conn.commit()

    doc = _ensure_presets()
    for preset in doc["workflow_presets"]:
        preset["options"]["keep_empty_dirs"] = False
    with _LOCK:
        _write_json(PRESETS_FILE, doc)


def _migrate_operation_items_v2() -> None:
    """老数据库的 operation_items 没有 group_id 列，补上（失败说明已存在）。"""
    with _connect() as conn:
        columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(operation_items)").fetchall()
        }
        if "group_id" not in columns:
            conn.execute("ALTER TABLE operation_items ADD COLUMN group_id TEXT")
            conn.commit()


def _migrate_operation_items_v5() -> None:
    """第 6 步：冲突解决需要记住用户选的处理方式（跳过 / 覆盖 / 生成副本 / 合并…）。"""
    with _connect() as conn:
        columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(operation_items)").fetchall()
        }
        if "choice" not in columns:
            conn.execute("ALTER TABLE operation_items ADD COLUMN choice TEXT NOT NULL DEFAULT ''")
            conn.commit()


def _migrate_operation_items_v7() -> None:
    """记录每个需要人拍板的条目是谁定的：人工 / 规则 / 未来 AI，以及决策时间。"""
    additions = {
        "decision_source": "TEXT NOT NULL DEFAULT ''",
        "rule_id": "TEXT NOT NULL DEFAULT ''",
        "decided_at": "TEXT NOT NULL DEFAULT ''",
    }
    with _connect() as conn:
        columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(operation_items)").fetchall()
        }
        for name, ddl in additions.items():
            if name not in columns:
                conn.execute(f"ALTER TABLE operation_items ADD COLUMN {name} {ddl}")
        conn.commit()


def _migrate_operations_v4() -> None:
    """第 4 步：执行记录增加进度字段（总数 / 已处理 / 当前文件 / 批次）。"""
    additions = {
        "total_items": "INTEGER NOT NULL DEFAULT 0",
        "processed_items": "INTEGER NOT NULL DEFAULT 0",
        "current_item": "TEXT NOT NULL DEFAULT ''",
        "batch_index": "INTEGER NOT NULL DEFAULT 0",
        "batch_count": "INTEGER NOT NULL DEFAULT 0",
    }
    with _connect() as conn:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(operations)").fetchall()}
        for name, ddl in additions.items():
            if name not in columns:
                conn.execute(f"ALTER TABLE operations ADD COLUMN {name} {ddl}")
        conn.commit()


def _migrate_settings_v2(had_presets: bool) -> None:
    """v2 迁移：设置页成为唯一权威。

    旧版本里预设选项会覆盖设置页，因此把“默认预设当时实际生效的选项”
    搬进 settings.json，保证升级后行为不变；之后运行期只读设置。
    如果旧配置里根本没有预设文件，就只把当前设置原样升到 v2，避免误伤手动设置。
    """
    raw = _read_json(CONFIG_FILE)
    version = 0
    if isinstance(raw, dict):
        try:
            version = int(raw.get("version") or 0)
        except (TypeError, ValueError):
            version = 0
    if version >= 2:
        return

    values = load_settings()
    if had_presets:
        doc = _ensure_presets()
        naming = next(
            (item for item in doc["naming_presets"] if item["is_default"]),
            doc["naming_presets"][0],
        )
        workflow = next(
            (item for item in doc["workflow_presets"] if item["is_default"]),
            doc["workflow_presets"][0],
        )
        merged = {**naming.get("options", {}), **workflow.get("options", {})}
        values.update(setting_values_from_preset_options(merged))
    save_settings(values)


def init_db() -> None:
    conn = _open_raw_connection(enable_wal=True)
    try:
        with conn:
            conn.executescript(SCHEMA)
    finally:
        conn.close()
    _migrate_operation_items_v2()
    _migrate_operation_items_v5()
    _migrate_operation_items_v7()
    _migrate_operations_v4()
    # 旧版本可能把预设存在 SQLite 里，迁移前先确认有没有可用的预设来源
    had_presets = PRESETS_FILE.exists() or bool(_legacy_rows("presets"))
    _ensure_presets()
    _ensure_rules()
    _ensure_groups()
    _ensure_assignments()
    _ensure_aliases()
    _migrate_keep_empty_dirs()
    _migrate_settings_v2(had_presets)
