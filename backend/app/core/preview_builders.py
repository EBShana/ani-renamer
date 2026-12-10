"""预览单行构建：视频、特典目录视频、字幕跟随、合集与特典重名兜底编号。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .lexicon import DEFAULT_SPECIALS_DIR_NAME
from .preview_helpers import (
    KINDS,
    ExistsCache,
    _group_for,
    _rel_parts,
    _safe_component,
    _season_folder,
    _season_number,
    _season_override_for,
    _show_folder,
    _special_season_order,
)
from .template import build_filename, sanitize_component


def _build_video(
    row: dict,
    kind: str,
    template: dict,
    settings: dict,
    group: dict,
    season_override: int | None = None,
    special_no_override: object | None = None,
    exists_cache: ExistsCache | None = None,
    episode_width: int = 0,
) -> dict:
    original = Path(row["path"])
    fields = dict(row.get("fields") or {})
    if kind == "special":
        # 特典统一放进特典季目录，文件名里的季号也固定为 0，避免 S01 与 Season 00 不一致
        fields["season"] = 0
        if not str(fields.get("special_type") or "").strip():
            fields["special_type"] = "SP"
        if special_no_override is not None:
            fields["special_no"] = special_no_override
        else:
            raw = row.get("special_no_raw")
            try:
                numeric = float(str(raw))
            except (TypeError, ValueError):
                numeric = None
            if numeric is not None and not numeric.is_integer():
                # 24.5 这类小数序号不能被压成 24
                fields["special_no"] = raw
    elif isinstance(season_override, int):
        # 用户在匹配页选定的季号，用于季目录和文件名里的 {season}
        fields["season"] = season_override
    render_row = {**row, "fields": fields}
    min_widths = {"episode": episode_width} if kind == "episode" and episode_width > 0 else None
    name, errors, warnings = build_filename(render_row, template, settings, min_widths=min_widths)

    item: dict[str, Any] = {
        "file_id": row.get("id"),
        "group_id": group.get("id") or row.get("group_id"),
        "original_path": str(original),
        "new_path": "",
        "new_name": name,
        "kind": kind,
        "category": "video",
        "action": "rename",
        "status": "ok",
        "messages": [],
    }

    identify = row.get("identify") if isinstance(row.get("identify"), dict) else None
    if identify is not None and not str(identify.get("work_id") or "").strip():
        # 第 3 步：未归属到作品的文件不能在预览 / 执行里改名
        item["status"] = "error"
        item["action"] = "skip"
        item["messages"] = ["尚未归属到作品：请先在「匹配作品」页的未归属区指派"]
        return item

    target: Path | None = None
    out_dir: Path | None = None
    target_root = Path(group["target"])

    preserve = bool(settings.get("naming.preserve_structure", False))
    if preserve:
        parts = _rel_parts(str(row.get("rel_path") or ""))[:-1]
        out_dir = target_root.joinpath(*parts) if parts else target_root
    elif errors:
        out_dir = None
    else:
        folder = _show_folder(fields, settings)
        if not folder:
            errors.append("未能生成作品文件夹（作品名和年份都为空）")
        else:
            specials_name = _safe_component(
                settings.get("naming.specials_dir") or DEFAULT_SPECIALS_DIR_NAME, settings
            ) or DEFAULT_SPECIALS_DIR_NAME
            if kind == "special":
                out_dir = target_root / folder / specials_name
            elif kind == "movie":
                if str(settings.get("naming.movie_layout") or "folder") == "special":
                    out_dir = target_root / folder / specials_name
                else:
                    out_dir = target_root / folder
            else:
                season = (
                    season_override
                    if isinstance(season_override, int)
                    else _season_number(row, kind, settings)
                )
                out_dir = target_root / folder / _season_folder(fields, season, settings)

    if not errors and out_dir is not None and name:
        target = out_dir / name

    if errors:
        item["status"] = "error"
        item["messages"] = errors + warnings
    elif target is None:
        item["status"] = "error"
        item["messages"] = warnings + ["无法计算目标路径"]
    elif target == original:
        item["status"] = "warning"
        item["messages"] = warnings + ["目标与源路径相同"]
    elif exists_cache.exists(target) if exists_cache is not None else target.exists():
        item["status"] = "warning"
        item["messages"] = warnings + ["目标文件已存在"]
    else:
        item["messages"] = warnings
    if target is not None:
        item["new_path"] = str(target)
    return item


def _special_inner_parts(row: dict) -> list[str]:
    """视频在特典文件夹内部的相对层级（含特典目录名本身）。"""
    parts = _rel_parts(str(row.get("rel_path") or ""))
    name = str(row.get("special_folder") or "").strip().lower()
    for index in range(len(parts) - 1, -1, -1):
        if name and parts[index].lower() == name:
            return parts[index:]
    return [parts[-1]] if parts else []


def _build_special_folder_video(
    row: dict,
    settings: dict,
    group: dict,
    decision: dict | None,
    base_root: Path | None = None,
) -> dict:
    """特典文件夹里的视频（选项 A）：跟着整个文件夹一起搬，不改名。"""
    original = Path(row["path"])
    item: dict[str, Any] = {
        "file_id": row.get("id"),
        "group_id": group.get("id") or row.get("group_id"),
        "original_path": str(original),
        "new_path": "",
        "new_name": original.name,
        "kind": row.get("kind") if row.get("kind") in KINDS else "special",
        "category": "video",
        "action": "skip",
        "status": "skip",
        "messages": [],
    }

    identify = row.get("identify") if isinstance(row.get("identify"), dict) else None
    if identify is not None and not str(identify.get("work_id") or "").strip():
        item["status"] = "error"
        item["messages"] = ["尚未归属到作品：请先在「匹配作品」页的未归属区指派"]
        return item

    if not isinstance(decision, dict):
        item["messages"] = [
            "随特典文件夹整体移动、不改名；先在「匹配作品」页确认这个特典目录属于哪部作品"
        ]
        return item

    if base_root is not None:
        target = Path(base_root)
    else:
        folder = _show_folder(
            {"series": decision.get("title") or "", "year": decision.get("year")}, settings
        )
        if not folder:
            item["status"] = "error"
            item["messages"] = ["未能生成作品文件夹（作品名和年份都为空）"]
            return item
        target = Path(group["target"]) / folder

    inner = _special_inner_parts(row)
    if inner:
        target = target.joinpath(*inner)
    item["new_path"] = str(target)
    item["messages"] = ["随特典文件夹整体移动，保留文件夹名和内部结构，视频/字幕不改名"]
    if target == original:
        item["status"] = "warning"
        item["messages"].append("已经在目标位置，无需移动")
    return item


def _build_subtitle(
    row: dict,
    videos_by_parent: dict[str, list[dict]],
    built: dict[str, dict],
    settings: dict,
    mode: str,
    exists_cache: ExistsCache | None = None,
) -> dict:
    """字幕跟随对应视频改名，保留语言后缀（如 .Chs&Jap）。"""
    original = Path(row["path"])
    stem = str(row.get("fields", {}).get("original_stem", ""))
    ext = str(row.get("fields", {}).get("ext", ""))
    item: dict = {
        "file_id": row.get("id"),
        "group_id": row.get("group_id"),
        "original_path": str(original),
        "new_path": "",
        "new_name": row["filename"],
        "kind": row.get("kind"),
        "category": "subtitle",
        "action": "skip",
        "status": "skip",
        "messages": [],
    }
    if mode != "follow":
        item["messages"] = ["字幕保持原名（可在设置里改为跟随视频）"]
        return item

    matched: tuple[str, dict] | None = None
    for video in videos_by_parent.get(row.get("parent", ""), []):
        if str(video.get("group_id") or "") != str(row.get("group_id") or ""):
            continue
        video_stem = str(video.get("fields", {}).get("original_stem", ""))
        if not video_stem or not stem.startswith(video_stem):
            continue
        if matched is None or len(video_stem) > len(matched[0]):
            matched = (video_stem, video)
    if matched is None:
        item["status"] = "warning"
        item["messages"] = ["未找到同名视频，字幕将跳过"]
        return item

    video_stem, video = matched
    target_video = built.get(video["id"], {})
    if (
        not target_video.get("new_path")
        or target_video.get("status") == "error"
        or target_video.get("action") != "rename"
    ):
        item["status"] = "warning"
        item["messages"] = ["对应视频不参与本次改名（可能是重复集或未归属），字幕一起跳过"]
        return item

    suffix = stem[len(video_stem) :]
    new_stem = Path(target_video["new_path"]).stem
    candidate = f"{new_stem}{suffix}.{ext}" if ext else f"{new_stem}{suffix}"
    forbidden = str(settings.get("naming.forbidden_chars", ""))
    max_bytes = int(settings.get("naming.max_filename_bytes", 240))
    name, truncated = sanitize_component(candidate, forbidden, max_bytes)
    if not name:
        item["status"] = "error"
        item["messages"] = ["无法生成字幕文件名"]
        return item

    target = Path(target_video["new_path"]).parent / name
    item["new_path"] = str(target)
    item["new_name"] = name
    item["action"] = "rename"
    exists = exists_cache.exists(target) if exists_cache is not None else target.exists()
    item["status"] = "warning" if exists else "ok"
    if truncated:
        item["messages"].append("字幕文件名过长，已截断")
    if exists:
        item["messages"].append("目标文件已存在")
    return item


def _build_collection(
    row: dict,
    settings: dict,
    group: dict,
    decision: dict | None,
    exists_cache: ExistsCache | None = None,
) -> dict:
    """合集文件：保留原名，按用户选择原样搬运或放进指定季目录；不做拆集。"""
    original = Path(row["path"])
    fields = dict(row.get("fields") or {})
    item: dict[str, Any] = {
        "file_id": row.get("id"),
        "group_id": group.get("id") or row.get("group_id"),
        "original_path": str(original),
        "new_path": "",
        "new_name": original.name,
        "kind": "collection",
        "category": "video",
        "action": "skip",
        "status": "skip",
        "collection": True,
        "collection_range": row.get("collection_range") or "",
        "messages": [],
    }

    identify = row.get("identify") if isinstance(row.get("identify"), dict) else None
    if identify is not None and not str(identify.get("work_id") or "").strip():
        item["status"] = "error"
        item["messages"] = ["合集文件尚未归属到作品：请先在「匹配作品」页的未归属区指派"]
        return item

    if not isinstance(decision, dict) or str(decision.get("action") or "") not in ("keep", "season"):
        item["messages"] = [
            f"识别为合集（{row.get('collection_range') or '多集'}），已标记但不会自动执行；"
            "请在「匹配作品」页的合集区选择「原样搬运」或「指定季存放」。"
            "合集不做拆集（拆分需要重新编码，超出范围）。"
        ]
        return item

    target_root = Path(group["target"])
    action = str(decision.get("action"))
    if action == "keep":
        parts = _rel_parts(str(row.get("rel_path") or ""))
        target = target_root.joinpath(*parts) if parts else target_root / original.name
        item["messages"] = ["按你的选择原样搬运（保留原文件名）"]
    else:
        season = decision.get("season")
        if not isinstance(season, int) or season < 0:
            season = _season_number(row, "episode", settings)
        folder = _show_folder(fields, settings)
        if not folder:
            item["status"] = "error"
            item["messages"] = ["未能生成作品文件夹（作品名和年份都为空）"]
            return item
        season_dir = _season_folder(fields, season, settings)
        target = target_root / folder / season_dir / original.name
        item["messages"] = [f"按你的选择作为整季合集放进 {season_dir}（保留原文件名）"]

    if target == original:
        item["messages"] = item["messages"] + ["已经在目标位置，无需移动"]
        return item
    item["new_path"] = str(target)
    item["new_name"] = target.name
    item["action"] = "rename"
    exists = exists_cache.exists(target) if exists_cache is not None else target.exists()
    item["status"] = "warning" if exists else "ok"
    if exists:
        item["messages"].append("目标文件已存在")
    return item


def _resolve_special_collisions(
    video_rows: list[dict],
    built: dict[str, dict],
    templates: dict[str, dict],
    settings: dict,
    groups: dict[str, dict],
    season_state: dict,
    special_video_policy: str,
    exists_cache: ExistsCache | None = None,
) -> None:
    """特典重名兜底：模板里的区分变量还不够用时，只把仍然撞名的那几条退回连续编号。"""
    special_rows = [
        row
        for row in video_rows
        if row.get("kind") == "special"
        and row["id"] in built
        and str(built[row["id"]].get("new_path") or "")
        # 选 A 时特典文件夹里的视频明确“不改名”，不参与自动编号
        and not (special_video_policy == "root" and row.get("special_folder"))
    ]
    if len(special_rows) < 2:
        return
    template = templates.get("special") or templates.get("episode")
    pattern = str((template or {}).get("pattern") or "")

    for _ in range(3):
        name_map: dict[str, list[dict]] = {}
        for row in special_rows:
            item = built[row["id"]]
            key = str(Path(item["new_path"]))
            name_map.setdefault(key, []).append(row)
        collided = [pair for pair in name_map.values() if len(pair) > 1]
        if not collided:
            break
        # 维护一份全局计数，避免每个撞名组都重新扫描全部 built
        path_counts: dict[str, int] = {}
        for item in built.values():
            new_path = item.get("new_path")
            if new_path:
                norm = str(Path(new_path))
                path_counts[norm] = path_counts.get(norm, 0) + 1

        for pair in collided:
            pair.sort(
                key=lambda item: (
                    _special_season_order(item, season_state),
                    str(item.get("rel_path") or ""),
                )
            )
            group = _group_for(pair[0], groups)
            for row in pair:
                old_path = built[row["id"]].get("new_path")
                if old_path:
                    norm = str(Path(old_path))
                    left = path_counts.get(norm, 0) - 1
                    if left <= 0:
                        path_counts.pop(norm, None)
                    else:
                        path_counts[norm] = left

            seq = 1
            for row in pair:
                while True:
                    if "{special_no}" in pattern:
                        candidate = _build_video(
                            row,
                            "special",
                            template,
                            settings,
                            group,
                            _season_override_for(row, season_state),
                            special_no_override=seq,
                            exists_cache=exists_cache,
                        )
                    else:
                        # 模板里没有 {special_no}：直接在文件名后面追加编号
                        candidate = _build_video(
                            row,
                            "special",
                            template,
                            settings,
                            group,
                            _season_override_for(row, season_state),
                            exists_cache=exists_cache,
                        )
                        if candidate.get("new_path"):
                            path = Path(candidate["new_path"])
                            candidate["new_name"] = f"{path.stem}{seq}{path.suffix}"
                            candidate["new_path"] = str(path.with_name(candidate["new_name"]))
                    cand_path = candidate.get("new_path")
                    cand_norm = str(Path(cand_path)) if cand_path else ""
                    if not cand_norm or cand_norm not in path_counts:
                        break
                    seq += 1
                built[row["id"]] = candidate
                if candidate.get("new_path"):
                    cand_norm = str(Path(candidate["new_path"]))
                    path_counts[cand_norm] = path_counts.get(cand_norm, 0) + 1
                seq += 1
