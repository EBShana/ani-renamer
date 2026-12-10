"""预览构建：按目录组 + 自动目录规范算目标路径，供预览与执行共用。

v3 起目录结构不由预设模板决定，而是统一按规范生成：
  正片  -> 目标目录/作品 (年份)/Season xx/文件名
  特典  -> 目标目录/作品 (年份)/特典季目录/文件名
  剧场版 -> 目标目录/作品 (年份)/文件名（或按设置放进特典季目录）
勾选“只重命名文件”后，改为 目标目录/源目录相对结构/新文件名。
"""

from __future__ import annotations

from pathlib import Path

from ..config import get_media_root
from .lexicon import DEFAULT_SPECIALS_DIR_NAME
from .preview_builders import (
    _build_collection,
    _build_special_folder_video,
    _build_subtitle,
    _build_video,
    _resolve_special_collisions,
)
from .preview_checks import (
    _apply_duplicate_decisions,
    _mark_target_collisions,
    _quality_warnings,
)
from .preview_folders import (
    _apply_folder_conflicts,
    _build_folder_rows,
    _compute_show_roots,
)
from .preview_helpers import (
    KINDS,
    SKIP_MESSAGE,
    ExistsCache,
    _asset_row,
    _group_for,
    _groups_of,
    _rel_parts,
    _season_number,
    _season_override_for,
    _split_rel,
    load_preset,
    merge_templates,
)

__all__ = [
    "KINDS",
    "SKIP_MESSAGE",
    "build_preview",
    "load_preset",
    "merge_templates",
    "_quality_warnings",
]


def _lookup_confirmed_special_dir(
    row: dict,
    confirmed_dirs: dict[tuple[str, str], dict],
) -> dict | None:
    """按祖先前缀 O(depth) 查找该视频是否属于已确认归属的特典目录。"""
    if not confirmed_dirs:
        return None
    gid = str(row.get("group_id") or "")
    rel_parts = str(row.get("rel_path") or "").split("/")
    for depth in range(1, len(rel_parts)):
        decision = confirmed_dirs.get((gid, "/".join(rel_parts[:depth])))
        if decision is not None:
            return decision
    return None


def _episode_scope_key(
    row: dict,
    season_state: dict,
    settings: dict,
) -> tuple[str, str, int]:
    """同一目录组 + 同一作品 + 同一季，作为集号自动对齐位数的统计范围。"""
    gid = str(row.get("group_id") or "")
    identify = row.get("identify") if isinstance(row.get("identify"), dict) else None
    work_key = str((identify or {}).get("work_id") or "").strip() or str(row.get("parent") or "")
    override = _season_override_for(row, season_state)
    season = override if isinstance(override, int) else _season_number(row, "episode", settings)
    return gid, work_key, season


def _parse_int_episode(value: object) -> int | None:
    if isinstance(value, bool) or value is None or value == "":
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    text = str(value).strip()
    if text.isdigit():
        num = int(text)
        return num if num > 0 else None
    return None


def _compute_episode_widths(
    all_files: list[dict],
    season_state: dict,
    settings: dict,
) -> dict[tuple[str, str, int], int]:
    """按“同作品同季”统计最大集号：达到 100 集及以上时返回对应位数（3 位、4 位等）。"""
    if not bool(settings.get("naming.auto_episode_padding", True)):
        return {}
    max_by_scope: dict[tuple[str, str, int], int] = {}
    for row in all_files:
        if row.get("category") != "video" or row.get("kind") != "episode":
            continue
        if row.get("collection"):
            continue
        ep = _parse_int_episode(row.get("episode"))
        if ep is None:
            ep = _parse_int_episode((row.get("fields") or {}).get("episode"))
        if ep is None:
            continue
        key = _episode_scope_key(row, season_state, settings)
        if ep > max_by_scope.get(key, 0):
            max_by_scope[key] = ep

    # 如果已匹配 TMDB 且该季总集数 >= 100（例如目前只下载了前 20 集），也按该季总集数对齐
    for key in list(max_by_scope.keys()):
        _, work_key, season = key
        state = season_state.get(work_key) if isinstance(season_state, dict) else None
        if not isinstance(state, dict):
            continue
        for season_info in state.get("seasons") or []:
            if not isinstance(season_info, dict):
                continue
            if season_info.get("season_number") == season:
                count = _parse_int_episode(season_info.get("episode_count"))
                if count and count > max_by_scope[key]:
                    max_by_scope[key] = count
                break

    return {
        key: len(str(max_ep))
        for key, max_ep in max_by_scope.items()
        if max_ep >= 100
    }


def build_preview(
    scan_payload: dict,
    preset: dict,
    settings: dict,
    templates_override: dict | None = None,
    file_ids: list[str] | None = None,
    limit: int = 0,
    subtitle_mode: str | None = None,
    folder_ids: list[str] | None = None,
) -> dict:
    templates = merge_templates(preset, templates_override)
    groups = _groups_of(scan_payload, settings)
    all_scan_files = scan_payload.get("files", [])
    rows = all_scan_files
    if file_ids is not None:
        selected = set(file_ids)
        rows = [row for row in rows if row["id"] in selected]
    if limit and limit > 0:
        rows = rows[:limit]

    if subtitle_mode not in ("follow", "keep"):
        subtitle_mode = str(settings.get("naming.subtitle_mode", "follow"))
    if scan_payload.get("queue"):
        subtitle_mode = "follow"
    preserve = bool(settings.get("naming.preserve_structure", False))
    specials_name = str(settings.get("naming.specials_dir") or DEFAULT_SPECIALS_DIR_NAME)
    special_video_policy = str(settings.get("execution.special_video_policy") or "root")
    exists_cache = ExistsCache()

    video_rows = [row for row in rows if row.get("category") == "video"]
    videos_by_parent: dict[str, list[dict]] = {}
    for row in video_rows:
        videos_by_parent.setdefault(row.get("parent", ""), []).append(row)

    built: dict[str, dict] = {}
    season_state = scan_payload.get("season_state")
    season_state = season_state if isinstance(season_state, dict) else {}
    collection_decisions = scan_payload.get("collection_decisions")
    collection_decisions = (
        collection_decisions if isinstance(collection_decisions, dict) else {}
    )
    special_decisions = scan_payload.get("special_decisions") or {}
    special_decisions = special_decisions if isinstance(special_decisions, dict) else {}
    confirmed_dirs: dict[tuple[str, str], dict] = {}
    for entry in scan_payload.get("ignored_dirs") or []:
        if not isinstance(entry, dict) or str(entry.get("reason") or "") != "special":
            continue
        gid = str(entry.get("group_id") or "")
        rel = str(entry.get("path") or "").strip("/")
        decision = special_decisions.get(f"{gid}:{rel}")
        if isinstance(decision, dict) and str(decision.get("title") or "").strip():
            confirmed_dirs[(gid, rel)] = decision

    episode_widths = _compute_episode_widths(all_scan_files, season_state, settings)

    for row in video_rows:
        group = _group_for(row, groups)
        if row.get("collection"):
            built[row["id"]] = _build_collection(
                row,
                settings,
                group,
                collection_decisions.get(str(row["id"])),
                exists_cache=exists_cache,
            )
            continue
        if row.get("special_folder") and special_video_policy == "root":
            continue
        if row.get("special_folder") and special_video_policy == "season":
            kind = "special"
        else:
            kind = row["kind"] if row["kind"] in templates else "episode"
        template = templates.get(kind) or templates.get("episode")
        ep_width = (
            episode_widths.get(_episode_scope_key(row, season_state, settings), 0)
            if kind == "episode"
            else 0
        )
        built[row["id"]] = _build_video(
            row,
            kind,
            template,
            settings,
            group,
            _season_override_for(row, season_state),
            exists_cache=exists_cache,
            episode_width=ep_width,
        )

    _resolve_special_collisions(
        video_rows,
        built,
        templates,
        settings,
        groups,
        season_state,
        special_video_policy,
        exists_cache=exists_cache,
    )

    duplicate_info = _apply_duplicate_decisions(
        video_rows, built, scan_payload.get("duplicate_decisions"), special_video_policy
    )

    asset_enabled = str(settings.get("execution.asset_policy") or "move") == "move"
    allowed_folders = set(folder_ids or [])
    restrict_folders = file_ids is not None or folder_ids is not None

    show_roots, sibling_roots, work_roots_by_work = _compute_show_roots(
        video_rows, built, specials_name, special_video_policy, settings
    )

    # 选项 A：补上特典文件夹内视频的预览落点（跟着整个文件夹搬、不改名）
    if special_video_policy == "root":
        for row in video_rows:
            if not row.get("special_folder") or row["id"] in built:
                continue
            group = _group_for(row, groups)
            decision = _lookup_confirmed_special_dir(row, confirmed_dirs)
            base_root = None
            if isinstance(decision, dict):
                work_id = str(decision.get("work_id") or "")
                votes = work_roots_by_work.get((str(row.get("group_id") or ""), work_id))
                if votes:
                    base_root = Path(votes.most_common(1)[0][0])
            built[row["id"]] = _build_special_folder_video(
                row, settings, group, decision, base_root
            )

    def asset_target(row: dict) -> tuple[Path | None, str]:
        group = _group_for(row, groups)
        target_root = Path(group["target"])
        rel = str(row.get("rel_path") or "")
        if preserve:
            parts = _rel_parts(rel)
            return (target_root.joinpath(*parts) if parts else target_root), ""
        group_id = str(row.get("group_id") or "")
        parent = str(row.get("parent") or "")
        sibling = sibling_roots.get((group_id, parent))
        if sibling is not None and parent:
            parent_parts = _rel_parts(parent)
            rel_parts = _rel_parts(rel)
            if rel_parts[: len(parent_parts)] == parent_parts and len(rel_parts) > len(parent_parts):
                inner_parts = rel_parts[len(parent_parts) :]
            else:
                inner_parts = [rel_parts[-1]] if rel_parts else []
            return sibling.joinpath(*inner_parts), ""
        key, inner = _split_rel(rel)
        root = show_roots.get((group_id, key))
        if root is None:
            return None, "未找到对应作品目录，无法移动"
        return root / inner, ""

    results: list[dict] = []
    for row in rows:
        category = row.get("category", "video")
        if category == "video":
            results.append(built[row["id"]])
        elif category == "subtitle":
            results.append(
                _build_subtitle(
                    row, videos_by_parent, built, settings, subtitle_mode, exists_cache=exists_cache
                )
            )
        else:
            target, note = asset_target(row)
            if target is None:
                results.append(
                    {
                        "file_id": row.get("id"),
                        "group_id": row.get("group_id"),
                        "original_path": row["path"],
                        "new_path": "",
                        "new_name": row["filename"],
                        "kind": row.get("kind"),
                        "category": category,
                        "action": "skip",
                        "status": "skip",
                        "messages": [note or SKIP_MESSAGE],
                    }
                )
            else:
                item = _asset_row(
                    Path(row["path"]),
                    target,
                    category,
                    asset_enabled,
                    row.get("id"),
                    row.get("group_id"),
                    exists_cache=exists_cache,
                )
                if note:
                    item["messages"].append(note)
                results.append(item)

    results.extend(
        _build_folder_rows(
            scan_payload=scan_payload,
            video_rows=video_rows,
            built=built,
            groups=groups,
            settings=settings,
            specials_name=specials_name,
            special_video_policy=special_video_policy,
            asset_enabled=asset_enabled,
            restrict_folders=restrict_folders,
            allowed_folders=allowed_folders,
            work_roots_by_work=work_roots_by_work,
            asset_target_fn=asset_target,
            exists_cache=exists_cache,
        )
    )

    _apply_folder_conflicts(
        results, settings, scan_payload, video_rows, season_state, exists_cache=exists_cache
    )

    entry_by_file: dict[str, str] = {}
    for entry in (scan_payload.get("queue") or {}).get("entries") or []:
        if not isinstance(entry, dict) or entry.get("is_folder"):
            continue
        for file_id in entry.get("file_ids") or []:
            entry_by_file[str(file_id)] = str(entry.get("entry_id") or "")
    for item in results:
        if item.get("category") == "folder":
            continue
        item["entry_id"] = entry_by_file.get(str(item.get("file_id")))

    _mark_target_collisions(results)
    _quality_warnings(results, video_rows, templates)

    summary = {"ok": 0, "warning": 0, "error": 0, "skip": 0}
    for item in results:
        summary[item["status"]] = summary.get(item["status"], 0) + 1

    return {
        "rows": results,
        "summary": summary,
        "duplicates": duplicate_info,
        "subtitle_mode": subtitle_mode,
        "is_sample": bool(scan_payload.get("is_sample")),
        "preset_id": preset["id"],
        "preset_name": preset["name"],
        "base_root": str(scan_payload.get("root") or get_media_root()),
        "groups": list(groups.values()),
    }
