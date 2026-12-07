"""两层预设（命名预设 + 工作流预设）的读写、版本迁移与导入导出。"""

from __future__ import annotations

import json
import uuid
from typing import Any

from ..config import (
    GLOBAL_ONLY_KEYS,
    LEGACY_PRESET_OPTION_KEYS,
    WORKFLOW_PRESET_OPTION_KEYS,
    default_naming_options,
    default_workflow_options,
    load_settings,
    naming_options_from_settings,
    setting_values_from_preset_options,
    workflow_options_from_settings,
)
from .db import (
    PRESETS_FILE,
    _LOCK,
    _legacy_rows,
    _now,
    _read_json,
    _repair_text,
    _write_json,
)

# v7：预设拆成两层——命名预设（模板 + 命名/落点选项）与工作流预设（其余选项）。
PRESETS_VERSION = 7

DEFAULT_TEMPLATES: dict[str, dict[str, str]] = {
    # v5：正片默认带上 {resolution}，同一集多版本时不会因为撞名直接失败；
    # 分辨率识别不到时变量为空，会被折叠掉，不会留下多余的空括号。
    # v6：正片默认带上 {version}，41v2 这类版本号不会在改名时丢掉；
    # 识别不到版本时变量为空，整段 [v{version}] 会被折叠，不影响普通文件。
    "episode": {
        "pattern": "{series} - S{season:02}E{episode:02} [{resolution}] [v{version}]",
        "output_mode": "filename",
    },
    # 内置特典模板：来源季在前（S01 CM01 / S02 NCOP01），用来区分同一作品不同季的同名特典。
    # {source_season} 为空时整段自动折叠，不会留下双空格或孤立的「-」。
    "special": {
        "pattern": "{series} - {source_season} {special_type}{special_no}[v{version}]",
        "output_mode": "filename",
    },
    "movie": {"pattern": "{series} ({year})", "output_mode": "filename"},
}

# 旧版内置模板 -> v3（统一 SxxExx）。只替换完全一致的旧内置写法，用户自定义模板保持不变。
LEGACY_PATTERN_V3: dict[str, str] = {
    "{series} - {episode:02}": "{series} - S{season:02}E{episode:02}",
    "[{group}] {series} - {episode:02} [{resolution}][{codec}]": "[{group}] {series} - S{season:02}E{episode:02} [{resolution}][{codec}]",
    "{series} - {special_type}{special_no:02}": "{series} - S{season:02}E{episode:02}",
    "[{group}] {series} - {special_type}{special_no:02} [{resolution}]": "[{group}] {series} - S{season:02}E{episode:02} [{resolution}]",
}

# 第 9 步：特典默认模板改为「作品名 - 特典类型+编号」，仍然放进特典季目录。
# 只替换完全一致的内置写法（v4 之前的默认），用户自定义模板保持不变。
LEGACY_SPECIAL_V4: dict[str, str] = {
    "{series} - S{season:02}E{episode:02}": "{series} - {special_type}{special_no}",
    "[{group}] {series} - S{season:02}E{episode:02} [{resolution}]": "[{group}] {series} - {special_type}{special_no} [{resolution}]",
}

# 第 10 步：内置正片模板加入 {resolution}，同一集多版本可以用清晰度区分。
# 只替换与旧内置写法完全一致的模板；用户自己改过的模板不会被覆盖。
LEGACY_EPISODE_V5: dict[str, str] = {
    "{series} - S{season:02}E{episode:02}": "{series} - S{season:02}E{episode:02} [{resolution}]",
}

# 第 11 步 / v6：内置正片模板加入 {version}，41v2 这类版本号不再丢失。
# 只替换与 v5 内置写法完全一致的模板；用户自己改过的模板不会被覆盖。
LEGACY_EPISODE_V6: dict[str, str] = {
    "{series} - S{season:02}E{episode:02} [{resolution}]": (
        "{series} - S{season:02}E{episode:02} [{resolution}] [v{version}]"
    ),
}

SEED_PRESETS: list[dict[str, Any]] = [
    {
        "id": "preset-simple",
        "name": "简洁命名",
        "is_default": True,
        "library_profile": "generic",
        "templates": DEFAULT_TEMPLATES,
    },
    {
        "id": "preset-technical",
        "name": "保留技术信息",
        "is_default": False,
        "library_profile": "generic",
        "templates": {
            "episode": {
                "pattern": "[{group}] {series} - S{season:02}E{episode:02} [{resolution}][{codec}]",
                "output_mode": "filename",
            },
            "special": {
                "pattern": "[{group}] {series} - {source_season} {special_type}{special_no}[v{version}] [{resolution}]",
                "output_mode": "filename",
            },
            "movie": {
                "pattern": "[{group}] {series} ({year}) [{resolution}][{codec}]",
                "output_mode": "filename",
            },
        },
    },
    {
        "id": "preset-jellyfin",
        "name": "Jellyfin 媒体库目录",
        "is_default": False,
        "library_profile": "jellyfin",
        "templates": {
            "episode": {
                "pattern": "{series} - S{season:02}E{episode:02} [{resolution}] [v{version}]",
                "output_mode": "filename",
            },
            "special": {
                "pattern": "{series} - {source_season} {special_type}{special_no}[v{version}]",
                "output_mode": "filename",
            },
            "movie": {
                "pattern": "{series} ({year})",
                "output_mode": "filename",
            },
        },
    },
]


def _normalize_option_map(
    options: dict[str, Any] | None, result: dict[str, Any]
) -> dict[str, Any]:
    if isinstance(options, dict):
        for key, default in result.items():
            if key not in options:
                continue
            value = options[key]
            if isinstance(default, bool):
                result[key] = bool(value)
            elif isinstance(default, int):
                try:
                    result[key] = int(value)
                except (TypeError, ValueError):
                    pass
            else:
                result[key] = _repair_text(str(value)[:2000])
    return result


def _normalize_naming_options(options: dict[str, Any] | None) -> dict[str, Any]:
    return _normalize_option_map(options, default_naming_options())


def _normalize_workflow_options(options: dict[str, Any] | None) -> dict[str, Any]:
    return _normalize_option_map(options, default_workflow_options())


def _split_legacy_structure(pattern: str) -> tuple[str, str]:
    """把旧版“完整路径模板”拆成（目录部分, 文件名部分）。

    v2 起界面不再编辑目录结构，但第 2 步才会改成自动生成目录；
    在此之前把旧目录部分保存在 legacy_dir 里继续沿用，避免行为突变。
    """
    parts = [part for part in pattern.replace("\\", "/").split("/") if part.strip()]
    if len(parts) <= 1:
        return "", (parts[0] if parts else pattern).strip()
    return "/".join(parts[:-1]), parts[-1]


def _normalize_templates(templates: dict[str, Any] | None) -> dict[str, dict[str, str]]:
    """v3：目录结构改为按规范自动生成，预设只保留文件名规则。

    旧预设里的 legacy_dir（目录部分）在升级时丢弃；旧内置模板的写法会替换为 SxxExx。
    """
    result: dict[str, dict[str, str]] = {}
    for kind in ("episode", "special", "movie"):
        value = templates.get(kind) if isinstance(templates, dict) else None
        base = DEFAULT_TEMPLATES[kind]
        if isinstance(value, dict):
            pattern = str(value.get("pattern", base["pattern"]))[:2000]
            legacy_dir = str(value.get("legacy_dir") or "")
            mode = "path" if value.get("output_mode") == "path" else "filename"
            if not legacy_dir and mode == "path":
                legacy_dir, pattern = _split_legacy_structure(pattern)
            pattern = LEGACY_PATTERN_V3.get(pattern.strip(), pattern.strip())
            result[kind] = {"pattern": pattern or base["pattern"], "output_mode": "filename"}
        else:
            result[kind] = dict(base)
    return result


def _normalize_naming_preset(
    item: dict[str, Any], fallback_id: str | None = None
) -> dict[str, Any]:
    now = _now()
    return {
        "id": str(item.get("id") or fallback_id or f"naming-{uuid.uuid4().hex[:10]}"),
        "name": _repair_text(str(item.get("name") or "未命名命名预设"))[:120],
        "is_default": bool(item.get("is_default")),
        "library_profile": str(item.get("library_profile") or "generic")[:40],
        "templates": _normalize_templates(item.get("templates")),
        "options": _normalize_naming_options(item.get("options")),
        "created_at": str(item.get("created_at") or now),
        "updated_at": str(item.get("updated_at") or now),
    }


def _normalize_workflow_preset(
    item: dict[str, Any], fallback_id: str | None = None
) -> dict[str, Any]:
    now = _now()
    return {
        "id": str(item.get("id") or fallback_id or f"workflow-{uuid.uuid4().hex[:10]}"),
        "name": _repair_text(str(item.get("name") or "未命名工作流预设"))[:120],
        "is_default": bool(item.get("is_default")),
        "library_profile": str(item.get("library_profile") or "generic")[:40],
        "naming_preset_id": str(item.get("naming_preset_id") or ""),
        "options": _normalize_workflow_options(item.get("options")),
        "created_at": str(item.get("created_at") or now),
        "updated_at": str(item.get("updated_at") or now),
    }


def _migrate_special_templates(presets: list[dict[str, Any]]) -> None:
    """v4 一次性迁移：把旧内置特典模板换成「作品名 - 特典类型+编号」。

    只在升级时执行一次，之后用户自己改成别的写法不会被反复覆盖。
    """
    for preset in presets:
        templates = preset.get("templates")
        if not isinstance(templates, dict):
            continue
        special = templates.get("special")
        if isinstance(special, dict):
            pattern = str(special.get("pattern") or "")
            if pattern in LEGACY_SPECIAL_V4:
                special["pattern"] = LEGACY_SPECIAL_V4[pattern]


def _migrate_episode_resolution_v5(presets: list[dict[str, Any]]) -> None:
    """v5 一次性迁移：给旧内置正片模板补上 {resolution}。

    只替换和旧内置写法完全一致的模板，用户改过的写法保持原样。
    """
    for preset in presets:
        templates = preset.get("templates")
        if not isinstance(templates, dict):
            continue
        episode = templates.get("episode")
        if isinstance(episode, dict):
            pattern = str(episode.get("pattern") or "")
            if pattern in LEGACY_EPISODE_V5:
                episode["pattern"] = LEGACY_EPISODE_V5[pattern]


def _migrate_episode_version_v6(presets: list[dict[str, Any]]) -> None:
    """v6 一次性迁移：给旧内置正片模板补上 {version}。

    只替换和 v5 内置写法完全一致的模板，用户改过的写法保持原样。
    """
    for preset in presets:
        templates = preset.get("templates")
        if not isinstance(templates, dict):
            continue
        episode = templates.get("episode")
        if isinstance(episode, dict):
            pattern = str(episode.get("pattern") or "")
            if pattern in LEGACY_EPISODE_V6:
                episode["pattern"] = LEGACY_EPISODE_V6[pattern]


def _seed_naming_presets() -> list[dict[str, Any]]:
    return [
        _normalize_naming_preset({**item, "options": default_naming_options()})
        for item in SEED_PRESETS
    ]


def _seed_workflow_presets() -> list[dict[str, Any]]:
    """三条内置预设各配一份同名工作流预设，并指向同名的命名预设。"""
    return [
        _normalize_workflow_preset(
            {
                "id": item["id"],
                "name": item["name"],
                "is_default": item["is_default"],
                "library_profile": item["library_profile"],
                "naming_preset_id": item["id"],
                "options": default_workflow_options(),
            }
        )
        for item in SEED_PRESETS
    ]


def _legacy_global_option_key(option: str) -> str:
    return {
        "tmdb_lang": "providers.tmdb_lang",
        "name_language_order": "metadata.name_language_order",
    }.get(option, "")


def _split_legacy_presets(
    presets: list[dict[str, Any]], global_settings: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """v7 一次性迁移：把“模板 + 全部选项”的单层预设拆成两层。

    只搬运能确认来源的值：旧快照里有的键按原值搬过去；旧快照里没有的键
    取默认值并写进迁移记录；无法归类或已改为全局的键也逐条记录，不靠猜。
    """
    record: dict[str, Any] = {
        "from_version": 6,
        "to_version": PRESETS_VERSION,
        "migrated_at": _now(),
        "filled_defaults": [],
        "dropped_keys": [],
        "global_only_ignored": [],
    }
    naming_presets: list[dict[str, Any]] = []
    workflow_presets: list[dict[str, Any]] = []
    for item in presets:
        preset_id = str(item.get("id") or f"preset-{uuid.uuid4().hex[:10]}")
        name = item.get("name")
        options = item.get("options") if isinstance(item.get("options"), dict) else {}
        naming_options: dict[str, Any] = {}
        workflow_options: dict[str, Any] = {}
        for key in default_naming_options():
            if key in options:
                naming_options[key] = options[key]
            else:
                record["filled_defaults"].append(
                    {"preset_id": preset_id, "layer": "naming", "key": key}
                )
        for key in default_workflow_options():
            if key in options:
                workflow_options[key] = options[key]
            else:
                record["filled_defaults"].append(
                    {"preset_id": preset_id, "layer": "workflow", "key": key}
                )
        for key, value in options.items():
            if key in naming_options or key in workflow_options:
                continue
            global_key = _legacy_global_option_key(key)
            if global_key in GLOBAL_ONLY_KEYS:
                if value != global_settings.get(global_key):
                    record["global_only_ignored"].append(
                        {
                            "preset_id": preset_id,
                            "key": global_key,
                            "preset_value": value,
                            "global_value": global_settings.get(global_key),
                        }
                    )
                continue
            record["dropped_keys"].append({"preset_id": preset_id, "key": key})
        naming_presets.append(
            _normalize_naming_preset(
                {
                    "id": preset_id,
                    "name": name,
                    "is_default": item.get("is_default"),
                    "library_profile": item.get("library_profile"),
                    "templates": item.get("templates"),
                    "options": naming_options,
                    "created_at": item.get("created_at"),
                    "updated_at": item.get("updated_at"),
                }
            )
        )
        workflow_presets.append(
            _normalize_workflow_preset(
                {
                    "id": preset_id,
                    "name": name,
                    "is_default": item.get("is_default"),
                    "library_profile": item.get("library_profile"),
                    "naming_preset_id": preset_id,
                    "options": workflow_options,
                    "created_at": item.get("created_at"),
                    "updated_at": item.get("updated_at"),
                }
            )
        )
    return naming_presets, workflow_presets, record


def _fix_preset_defaults_and_links(
    naming: list[dict[str, Any]], workflow: list[dict[str, Any]]
) -> bool:
    """保证两层都各有一个默认预设，并把断掉的工作流→命名引用指回默认命名预设。"""
    changed = False
    if naming and not any(item["is_default"] for item in naming):
        naming[0]["is_default"] = True
        changed = True
    naming_ids = {item["id"] for item in naming}
    default_naming = next(
        (item["id"] for item in naming if item["is_default"]), naming[0]["id"] if naming else ""
    )
    for item in workflow:
        if not item.get("naming_preset_id") or item["naming_preset_id"] not in naming_ids:
            item["naming_preset_id"] = default_naming
            changed = True
    if workflow and not any(item["is_default"] for item in workflow):
        workflow[0]["is_default"] = True
        changed = True
    return changed


def _presets_doc(
    naming: list[dict[str, Any]],
    workflow: list[dict[str, Any]],
    migration: dict[str, Any] | None = None,
) -> dict[str, Any]:
    default_workflow = next(
        (item["id"] for item in workflow if item["is_default"]),
        workflow[0]["id"] if workflow else "",
    )
    default_naming = next(
        (item["id"] for item in naming if item["is_default"]),
        naming[0]["id"] if naming else "",
    )
    doc: dict[str, Any] = {
        "version": PRESETS_VERSION,
        "default_id": default_workflow,
        "default_naming_id": default_naming,
        "naming_presets": naming,
        "workflow_presets": workflow,
    }
    if migration is not None:
        doc["migration"] = migration
    return doc


def _ensure_presets() -> dict[str, Any]:
    """确保 presets.json 存在；旧版单层预设会一次性拆成命名预设 + 工作流预设。"""
    with _LOCK:
        doc = _read_json(PRESETS_FILE)
        if isinstance(doc, dict) and isinstance(doc.get("naming_presets"), list):
            naming = [
                _normalize_naming_preset(item, item.get("id"))
                for item in doc["naming_presets"]
                if isinstance(item, dict)
            ]
            workflow = [
                _normalize_workflow_preset(item, item.get("id"))
                for item in doc.get("workflow_presets") or []
                if isinstance(item, dict)
            ]
            if not naming:
                naming = _seed_naming_presets()
            if not workflow:
                workflow = _seed_workflow_presets()
            changed = _fix_preset_defaults_and_links(naming, workflow)
            migration = doc.get("migration") if isinstance(doc.get("migration"), dict) else None
            normalized = _presets_doc(naming, workflow, migration)
            if doc.get("version") != PRESETS_VERSION or changed:
                _write_json(PRESETS_FILE, normalized)
            return normalized

        legacy: list[dict[str, Any]] = []
        if isinstance(doc, dict) and isinstance(doc.get("presets"), list) and doc["presets"]:
            legacy = [item for item in doc["presets"] if isinstance(item, dict)]
        else:
            for row in _legacy_rows("presets"):
                try:
                    templates = json.loads(row.get("templates") or "{}")
                except (TypeError, ValueError):
                    templates = {}
                try:
                    options = json.loads(row.get("options") or "{}")
                except (TypeError, ValueError):
                    options = {}
                legacy.append(
                    {
                        "id": row.get("id"),
                        "name": row.get("name"),
                        "is_default": bool(row.get("is_default")),
                        "library_profile": row.get("library_profile"),
                        "templates": templates,
                        "options": options,
                        "created_at": row.get("created_at"),
                        "updated_at": row.get("updated_at"),
                    }
                )
        if legacy:
            _migrate_special_templates(legacy)
            _migrate_episode_resolution_v5(legacy)
            _migrate_episode_version_v6(legacy)
            naming, workflow, record = _split_legacy_presets(legacy, load_settings())
        else:
            naming = _seed_naming_presets()
            workflow = _seed_workflow_presets()
            record = {
                "from_version": 0,
                "to_version": PRESETS_VERSION,
                "migrated_at": _now(),
                "filled_defaults": [],
                "dropped_keys": [],
                "global_only_ignored": [],
            }
        _fix_preset_defaults_and_links(naming, workflow)
        normalized = _presets_doc(naming, workflow, record)
        _write_json(PRESETS_FILE, normalized)
        return normalized


def _sorted_presets(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        items, key=lambda item: (0 if item["is_default"] else 1, item["name"])
    )


def list_naming_presets() -> list[dict[str, Any]]:
    doc = _ensure_presets()
    return _sorted_presets(
        [_normalize_naming_preset(item, item.get("id")) for item in doc["naming_presets"]]
    )


def list_workflow_presets() -> list[dict[str, Any]]:
    doc = _ensure_presets()
    return _sorted_presets(
        [
            _normalize_workflow_preset(item, item.get("id"))
            for item in doc["workflow_presets"]
        ]
    )


def get_naming_preset(preset_id: str) -> dict[str, Any] | None:
    return next((item for item in list_naming_presets() if item["id"] == preset_id), None)


def get_workflow_preset(preset_id: str) -> dict[str, Any] | None:
    return next(
        (item for item in list_workflow_presets() if item["id"] == preset_id), None
    )


def get_default_naming_preset() -> dict[str, Any] | None:
    presets = list_naming_presets()
    return next((item for item in presets if item["is_default"]), presets[0] if presets else None)


def get_default_workflow_preset() -> dict[str, Any] | None:
    presets = list_workflow_presets()
    return next((item for item in presets if item["is_default"]), presets[0] if presets else None)


# 兼容旧调用：预览、AI 规律和回归脚本只关心“带模板的那层”，即命名预设。
def list_presets() -> list[dict[str, Any]]:
    return list_naming_presets()


def get_preset(preset_id: str) -> dict[str, Any] | None:
    return get_naming_preset(preset_id)


def get_default_preset() -> dict[str, Any] | None:
    return get_default_naming_preset()


def _naming_options_from_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """保存命名预设：显式传入就用传入值，否则记录当前设置里的命名部分。"""
    options = payload.get("options")
    if isinstance(options, dict) and options:
        return options
    return naming_options_from_settings(load_settings())


def _workflow_options_from_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """保存工作流预设：显式传入就用传入值，否则记录当前设置里的工作流部分。"""
    options = payload.get("options")
    if isinstance(options, dict) and options:
        return options
    return workflow_options_from_settings(load_settings())


def create_naming_preset(payload: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        doc = _ensure_presets()
        preset = _normalize_naming_preset(
            {
                "id": payload.get("id"),
                "name": payload.get("name"),
                "is_default": False,
                "library_profile": payload.get("library_profile"),
                "templates": payload.get("templates"),
                "options": _naming_options_from_payload(payload),
            }
        )
        doc["naming_presets"].append(preset)
        _write_json(PRESETS_FILE, doc)
    return get_naming_preset(preset["id"])  # type: ignore[return-value]


def update_naming_preset(
    preset_id: str, payload: dict[str, Any]
) -> dict[str, Any] | None:
    with _LOCK:
        doc = _ensure_presets()
        target = next(
            (item for item in doc["naming_presets"] if item["id"] == preset_id), None
        )
        if target is None:
            return None
        updated = _normalize_naming_preset(
            {
                "id": preset_id,
                "name": payload.get("name", target["name"]),
                "is_default": target["is_default"],
                "library_profile": payload.get("library_profile", target["library_profile"]),
                "templates": payload.get("templates", target["templates"]),
                "options": _naming_options_from_payload(payload),
                "created_at": target["created_at"],
                "updated_at": _now(),
            }
        )
        doc["naming_presets"][doc["naming_presets"].index(target)] = updated
        _write_json(PRESETS_FILE, doc)
    return get_naming_preset(preset_id)


def naming_preset_references(preset_id: str) -> list[dict[str, Any]]:
    """哪些工作流预设正在使用这个命名预设。删除前用来给出明确提示。"""
    return [
        {"id": item["id"], "name": item["name"]}
        for item in list_workflow_presets()
        if item.get("naming_preset_id") == preset_id
    ]


def delete_naming_preset(preset_id: str) -> bool:
    with _LOCK:
        doc = _ensure_presets()
        target = next(
            (item for item in doc["naming_presets"] if item["id"] == preset_id), None
        )
        if target is None:
            return False
        doc["naming_presets"].remove(target)
        _fix_preset_defaults_and_links(doc["naming_presets"], doc["workflow_presets"])
        _write_json(PRESETS_FILE, doc)
    return True


def set_default_naming_preset(preset_id: str) -> dict[str, Any] | None:
    with _LOCK:
        doc = _ensure_presets()
        target = next(
            (item for item in doc["naming_presets"] if item["id"] == preset_id), None
        )
        if target is None:
            return None
        for item in doc["naming_presets"]:
            item["is_default"] = item["id"] == preset_id
        doc["default_naming_id"] = preset_id
        _write_json(PRESETS_FILE, doc)
    return get_naming_preset(preset_id)


def duplicate_naming_preset(preset_id: str) -> dict[str, Any] | None:
    source = get_naming_preset(preset_id)
    if not source:
        return None
    return create_naming_preset(
        {
            "name": f"{source['name']} 副本",
            "library_profile": source["library_profile"],
            "templates": source["templates"],
            "options": source.get("options"),
        }
    )


def create_workflow_preset(payload: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        doc = _ensure_presets()
        preset = _normalize_workflow_preset(
            {
                "id": payload.get("id"),
                "name": payload.get("name"),
                "is_default": False,
                "library_profile": payload.get("library_profile"),
                "naming_preset_id": payload.get("naming_preset_id"),
                "options": _workflow_options_from_payload(payload),
            }
        )
        doc["workflow_presets"].append(preset)
        _fix_preset_defaults_and_links(doc["naming_presets"], doc["workflow_presets"])
        _write_json(PRESETS_FILE, doc)
    return get_workflow_preset(preset["id"])  # type: ignore[return-value]


def update_workflow_preset(
    preset_id: str, payload: dict[str, Any]
) -> dict[str, Any] | None:
    with _LOCK:
        doc = _ensure_presets()
        target = next(
            (item for item in doc["workflow_presets"] if item["id"] == preset_id), None
        )
        if target is None:
            return None
        naming_ids = {item["id"] for item in doc["naming_presets"]}
        naming_preset_id = payload.get("naming_preset_id", target.get("naming_preset_id", ""))
        if naming_preset_id and naming_preset_id not in naming_ids:
            raise ValueError("指定的命名预设不存在")
        updated = _normalize_workflow_preset(
            {
                "id": preset_id,
                "name": payload.get("name", target["name"]),
                "is_default": target["is_default"],
                "library_profile": payload.get("library_profile", target["library_profile"]),
                "naming_preset_id": naming_preset_id,
                "options": _workflow_options_from_payload(payload),
                "created_at": target["created_at"],
                "updated_at": _now(),
            }
        )
        doc["workflow_presets"][doc["workflow_presets"].index(target)] = updated
        _write_json(PRESETS_FILE, doc)
    return get_workflow_preset(preset_id)


def delete_workflow_preset(preset_id: str) -> bool:
    with _LOCK:
        doc = _ensure_presets()
        target = next(
            (item for item in doc["workflow_presets"] if item["id"] == preset_id), None
        )
        if target is None:
            return False
        doc["workflow_presets"].remove(target)
        _fix_preset_defaults_and_links(doc["naming_presets"], doc["workflow_presets"])
        _write_json(PRESETS_FILE, doc)
    return True


def set_default_workflow_preset(preset_id: str) -> dict[str, Any] | None:
    with _LOCK:
        doc = _ensure_presets()
        target = next(
            (item for item in doc["workflow_presets"] if item["id"] == preset_id), None
        )
        if target is None:
            return None
        for item in doc["workflow_presets"]:
            item["is_default"] = item["id"] == preset_id
        doc["default_id"] = preset_id
        _write_json(PRESETS_FILE, doc)
    return get_workflow_preset(preset_id)


def duplicate_workflow_preset(preset_id: str) -> dict[str, Any] | None:
    source = get_workflow_preset(preset_id)
    if not source:
        return None
    return create_workflow_preset(
        {
            "name": f"{source['name']} 副本",
            "library_profile": source["library_profile"],
            "naming_preset_id": source.get("naming_preset_id"),
            "options": source.get("options"),
        }
    )


def export_presets() -> dict[str, Any]:
    """导出两层预设。version 2 是拆分后的结构，导入时仍兼容旧 version 1 文件。"""
    doc = _ensure_presets()
    naming = []
    for item in doc["naming_presets"]:
        preset = _normalize_naming_preset(item, item.get("id"))
        preset.pop("created_at", None)
        preset.pop("updated_at", None)
        preset["is_default"] = False
        naming.append(preset)
    workflow = []
    for item in doc["workflow_presets"]:
        preset = _normalize_workflow_preset(item, item.get("id"))
        preset.pop("created_at", None)
        preset.pop("updated_at", None)
        preset["is_default"] = False
        workflow.append(preset)
    return {"version": 2, "naming_presets": naming, "workflow_presets": workflow}


def import_presets(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """导入预设：新的两层文件直接分层导入，旧版单层文件自动拆成两层。

    导入会生成新的 id，因此工作流预设里指向命名预设的引用要同步换成新 id，
    否则导进来就会指到不存在的命名预设。
    """
    created: list[dict[str, Any]] = []

    def _import_naming(items: list[dict[str, Any]]) -> dict[str, str]:
        mapping: dict[str, str] = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            result = create_naming_preset(
                {
                    "name": str(item.get("name", "导入命名预设"))[:120],
                    "library_profile": item.get("library_profile", "generic"),
                    "templates": item.get("templates") or {},
                    "options": item.get("options") or {},
                }
            )
            if isinstance(item.get("id"), str) and item.get("id"):
                mapping[item["id"]] = result["id"]
            created.append(result)
        return mapping

    def _import_workflow(items: list[dict[str, Any]], mapping: dict[str, str]) -> None:
        for item in items:
            if not isinstance(item, dict):
                continue
            source_ref = item.get("naming_preset_id")
            created.append(
                create_workflow_preset(
                    {
                        "name": str(item.get("name", "导入工作流预设"))[:120],
                        "library_profile": item.get("library_profile", "generic"),
                        "naming_preset_id": mapping.get(str(source_ref), ""),
                        "options": item.get("options") or {},
                    }
                )
            )

    if isinstance(payload.get("naming_presets"), list):
        mapping = _import_naming(list(payload.get("naming_presets") or []))
        _import_workflow(list(payload.get("workflow_presets") or []), mapping)
        return created
    legacy = [
        item for item in payload.get("presets", []) if isinstance(item, dict)
    ]
    if legacy:
        _migrate_special_templates(legacy)
        _migrate_episode_resolution_v5(legacy)
        _migrate_episode_version_v6(legacy)
        naming, workflow, _record = _split_legacy_presets(legacy, load_settings())
        mapping = _import_naming(naming)
        _import_workflow(workflow, mapping)
    return created
