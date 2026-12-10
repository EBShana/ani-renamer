"""预览模块共用的路径、目录组、季号与存在性缓存工具。"""

from __future__ import annotations

import os
import re
from pathlib import Path, PurePosixPath

from ..config import get_media_root
from ..store import get_preset, list_presets
from .lexicon import (
    SEASON_FOLDER_NAME_RE,
    SPECIAL_SEASON_FOLDER_NAMES,
)
from .template import render_pattern, sanitize_component

DEFAULT_SHOW_FOLDER_TEMPLATE = "{series} ({year})"
DEFAULT_SEASON_FOLDER_TEMPLATE = "Season {season:02}"
_CN_SEASON_FOLDER_RE = re.compile(r"^第\s*\d{1,3}\s*[季期]$")
_TPL_TOKEN_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)(?::[^{}]*)?\}")

KINDS = ("episode", "special", "movie")
SKIP_MESSAGE = "该类别暂不参与重命名（后续版本可扩展）"


class ExistsCache:
    """单次预览内缓存目标目录清单，避免对目标路径重复做数千次 stat()。"""

    def __init__(self) -> None:
        # key -> (exact_names, lower_names) 或 None（目录不存在/不可读）
        self._dirs: dict[str, tuple[set[str], set[str]] | None] = {}

    def exists(self, target: Path) -> bool:
        parent = target.parent
        key = str(parent)
        if key not in self._dirs:
            try:
                with os.scandir(parent) as iterator:
                    exact = {entry.name for entry in iterator}
                self._dirs[key] = (exact, {name.lower() for name in exact})
            except OSError:
                self._dirs[key] = None
        entry = self._dirs[key]
        if entry is None:
            return False
        exact, lowered = entry
        name = target.name
        if name in exact:
            return True
        if name.lower() not in lowered:
            return False
        # 仅在可能命中大小写不敏感文件系统时做一次最终确认
        return target.exists()


def _split_rel(rel_path: str) -> tuple[str, str]:
    """把组内相对路径拆成（第一层目录, 其余相对路径）。"""
    parts = PurePosixPath(rel_path.replace("\\", "/")).parts
    if len(parts) <= 1:
        return "", parts[-1] if parts else ""
    return parts[0], "/".join(parts[1:])


def _rel_parts(rel_path: str) -> list[str]:
    return [part for part in PurePosixPath(rel_path.replace("\\", "/")).parts if part not in ("", ".")]


def _custom_season_folder_matches(name: str, pattern: str) -> bool:
    """判断目录名是否符合用户自定义的季文件夹模板（如 第{season:02}季 / S{season:02}）。"""
    tpl = str(pattern or "").strip()
    if not tpl or tpl == DEFAULT_SEASON_FOLDER_TEMPLATE:
        return False
    parts: list[str] = []
    pos = 0
    has_season = False
    for m in _TPL_TOKEN_RE.finditer(tpl):
        if m.start() > pos:
            parts.append(re.escape(tpl[pos : m.start()]))
        key = m.group(1)
        if key == "season":
            has_season = True
            parts.append(r"\d{1,3}")
        else:
            parts.append(r".+?")
        pos = m.end()
    if pos < len(tpl):
        parts.append(re.escape(tpl[pos:]))
    if not has_season:
        return False
    regex = "^" + "".join(parts) + "$"
    try:
        return bool(re.fullmatch(regex, name.strip(), re.IGNORECASE))
    except re.error:
        return False


def is_season_folder_name(
    name: str,
    specials_name: str = "Season 00",
    settings: dict | None = None,
) -> bool:
    """判断一个目录名是否为季目录或特典季目录（兼容默认与自定义季文件夹格式）。"""
    cleaned = name.strip()
    lowered = cleaned.lower()
    if not lowered:
        return False
    if (
        lowered in SPECIAL_SEASON_FOLDER_NAMES
        or bool(SEASON_FOLDER_NAME_RE.fullmatch(lowered))
        or bool(_CN_SEASON_FOLDER_RE.fullmatch(cleaned))
        or lowered == str(specials_name or "").strip().lower()
    ):
        return True
    if settings:
        cfg_specials = str(settings.get("naming.specials_dir") or "").strip().lower()
        if cfg_specials and lowered == cfg_specials:
            return True
        custom_tpl = str(settings.get("naming.season_folder_template") or "").strip()
        if _custom_season_folder_matches(cleaned, custom_tpl):
            return True
    return False


def _is_organizer_segment(name: str, specials_name: str, settings: dict | None = None) -> bool:
    return is_season_folder_name(name, specials_name, settings)


def _show_root(target: Path, specials_name: str, settings: dict | None = None) -> Path:
    """从目标文件路径向上找作品根目录（跳过 Season xx / Specials / 自定义季目录层级）。"""
    folder = target.parent
    while folder.parent != folder and _is_organizer_segment(folder.name, specials_name, settings):
        folder = folder.parent
    return folder


def _asset_row(
    original: Path,
    target: Path,
    category: str,
    enabled: bool,
    file_id: str | None = None,
    group_id: str | None = None,
    exists_cache: ExistsCache | None = None,
) -> dict:
    item: dict = {
        "file_id": file_id,
        "group_id": group_id,
        "original_path": str(original),
        "new_path": "",
        "new_name": target.name,
        "kind": "asset",
        "category": category,
        "action": "skip",
        "status": "skip",
        "messages": [],
    }
    if not enabled:
        item["messages"] = ["按设置保留在原处（可在设置页把“特典等其余文件处理”改为移动）"]
        return item
    if str(target) == str(original):
        item["messages"] = ["已经在目标位置，无需移动"]
        return item
    item["new_path"] = str(target)
    item["action"] = "rename"
    exists = exists_cache.exists(target) if exists_cache is not None else target.exists()
    item["status"] = "warning" if exists else "ok"
    if exists:
        item["messages"] = ["目标已存在"]
    return item


def load_preset(preset_id: str | None) -> dict | None:
    """按 id 取预设；未指定或找不到时退回默认预设。"""
    preset = get_preset(preset_id) if preset_id else None
    if preset is not None:
        return preset
    presets = list_presets()
    if not presets:
        return None
    return next((item for item in presets if item.get("is_default")), presets[0])


def _compose_template(spec: dict) -> dict:
    """v3：预设只保存文件名规则，目录由系统自动生成。"""
    return {"pattern": str(spec.get("pattern", "")), "output_mode": "filename"}


def merge_templates(preset: dict, overrides: dict | None) -> dict[str, dict]:
    templates = {
        kind: _compose_template(value)
        for kind, value in (preset.get("templates") or {}).items()
        if kind in KINDS
    }
    if overrides:
        for kind, spec in overrides.items():
            if kind not in KINDS:
                continue
            templates[kind] = _compose_template(spec)
    return templates


def _safe_component(text: object, settings: dict) -> str:
    forbidden = str(settings.get("naming.forbidden_chars", ""))
    max_bytes = int(settings.get("naming.max_filename_bytes", 240))
    value, _ = sanitize_component(str(text or "").strip(), forbidden, max_bytes)
    return value


def _show_folder(fields: dict, settings: dict) -> str:
    """作品根目录文件夹名：默认 {series} ({year})，支持自定义 naming.show_folder_template。"""
    pattern = str(settings.get("naming.show_folder_template") or "").strip() or DEFAULT_SHOW_FOLDER_TEMPLATE
    rendered, errors = render_pattern(pattern, fields, settings)
    if not errors and rendered:
        cleaned = _safe_component(rendered, settings)
        if cleaned:
            return cleaned
    series = _safe_component(fields.get("series") or "", settings)
    year_text = str(fields.get("year") or "").strip()
    year = _safe_component(year_text, settings) if year_text else ""
    if series and year:
        return f"{series} ({year})"
    return series or year


def _season_folder(fields: dict, season: int, settings: dict) -> str:
    """正片季文件夹名：默认 Season {season:02}，支持自定义 naming.season_folder_template。"""
    pattern = str(settings.get("naming.season_folder_template") or "").strip() or DEFAULT_SEASON_FOLDER_TEMPLATE
    rendered, errors = render_pattern(pattern, {**fields, "season": season}, settings)
    if not errors and rendered:
        cleaned = _safe_component(rendered, settings)
        if cleaned:
            return cleaned
    return f"Season {season:02d}"


def _special_remainder(rel_path: str, title: str) -> str:
    """特典目录相对作品目录的剩余部分；保留「Extras/CDs」这类子层级。"""
    parts = [part for part in rel_path.replace("\\", "/").split("/") if part]
    if not parts:
        return ""
    key = re.sub(r"[^\w\u4e00-\u9fff]+", "", title.lower())
    for index, part in enumerate(parts):
        value = re.sub(r"[^\w\u4e00-\u9fff]+", "", part.lower())
        if key and value and (value == key or key in value or value in key):
            rest = parts[index + 1 :]
            return "/".join(rest) if rest else parts[-1]
    return parts[-1]


def _season_number(row: dict, kind: str, settings: dict) -> int:
    if kind == "special":
        return 0
    value = row.get("season")
    if isinstance(value, int) and value >= 0:
        return value
    text = str((row.get("fields") or {}).get("season") or "").strip()
    if text.isdigit():
        return int(text)
    try:
        return int(settings.get("parse.default_season", 1))
    except (TypeError, ValueError):
        return 1


def _groups_of(scan_payload: dict, settings: dict) -> dict[str, dict]:
    """扫描时保存的目录组快照。"""
    base = Path(scan_payload.get("root") or get_media_root())
    groups = scan_payload.get("groups") or []
    result: dict[str, dict] = {}
    for item in groups:
        if not isinstance(item, dict):
            continue
        group_id = str(item.get("id") or "")
        source = Path(str(item.get("source") or base))
        target = Path(str(item.get("target") or source))
        result[group_id] = {
            "id": group_id,
            "name": str(item.get("name") or ""),
            "source": str(source),
            "target": str(target),
        }
    if not result:
        result[""] = {
            "id": "",
            "name": "",
            "source": str(base),
            "target": str(base),
        }
    return result


def _group_for(row: dict, groups: dict[str, dict]) -> dict:
    group = groups.get(str(row.get("group_id") or ""))
    if group is not None:
        return group
    if "" in groups:
        return groups[""]
    return next(iter(groups.values()))


def _season_override_for(row: dict, season_state: dict) -> int | None:
    """用户在匹配页确认过的季号；特典、电影、待确认、换作品后都不生效。"""
    if row.get("kind") != "episode":
        return None
    identify = row.get("identify") if isinstance(row.get("identify"), dict) else {}
    work_id = str(identify.get("work_id") or "")
    info = season_state.get(work_id) if work_id and isinstance(season_state, dict) else None
    if not isinstance(info, dict):
        return None
    choice = info.get("choice")
    if not isinstance(choice, int) or choice < 0:
        return None
    fields = row.get("fields") or {}
    tmdb_id = str(fields.get("tmdb_id") or "")
    if tmdb_id and str(info.get("tmdb_id") or "") != tmdb_id:
        # 重新匹配到了别的 TMDB 作品，旧选择作废
        return None
    return choice


def _special_season_order(row: dict, season_state: dict) -> int:
    """撞名编号时的排序依据：先按季号升序，季号未知的排在最后。

    季号优先取用户在匹配页为这个作品选定的季；没选时退回文件自身识别到的季。
    只影响编号顺序，不改变任何文件的季目录。
    """
    identify = row.get("identify") if isinstance(row.get("identify"), dict) else {}
    work_id = str(identify.get("work_id") or "")
    info = season_state.get(work_id) if work_id and isinstance(season_state, dict) else None
    if isinstance(info, dict):
        choice = info.get("choice")
        tmdb_id = str((row.get("fields") or {}).get("tmdb_id") or "")
        if isinstance(choice, int) and choice >= 0 and (
            not tmdb_id or str(info.get("tmdb_id") or "") == tmdb_id
        ):
            return choice
    season = row.get("season")
    if isinstance(season, int) and season > 0:
        return season
    return 10**6
