"""预览里的作品目录推断、素材文件夹移动与同名素材文件夹撞名处理。"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Callable

from ..config import get_media_root
from .preview_helpers import (
    ExistsCache,
    _asset_row,
    _rel_parts,
    _safe_component,
    _show_folder,
    _show_root,
    _special_remainder,
    _split_rel,
)

FOLDER_SUFFIX_RE = re.compile(r"\{(name|season|source_season)(?::(0?2))?\}")


def _folder_entry_rel(item: dict) -> str:
    """从 folder 行的 entry_id（d:组:相对路径）取回相对路径。"""
    entry = str(item.get("entry_id") or "")
    parts = entry.split(":", 2)
    return parts[2] if len(parts) == 3 and parts[0] == "d" else ""


def _render_folder_suffix(pattern: str, name: str, season: int) -> str:
    """素材文件夹撞名时的改名：支持 {name} / {season} / {season:02} / {source_season}。"""

    def replace(match: re.Match) -> str:
        key, spec = match.group(1), match.group(2)
        if key == "name":
            return name
        if key == "source_season":
            return f"S{season:02d}"
        value = str(season)
        return value.zfill(2) if spec else value

    text = FOLDER_SUFFIX_RE.sub(replace, str(pattern or ""))
    text = re.sub(r"\{[^{}]*\}", "", text)
    text = re.sub(r"\s+", " ", text).strip(" -_.")
    return text


def _folder_source_season(
    rel: str,
    group_id: str,
    video_rows: list[dict],
    season_state: dict,
    work_id: str,
) -> tuple[int | None, str]:
    """素材文件夹属于第几季：匹配页选定季 → 同目录视频识别到的季。"""
    if work_id and isinstance(season_state, dict):
        info = season_state.get(work_id)
        if isinstance(info, dict):
            choice = info.get("choice")
            if isinstance(choice, int) and choice >= 0:
                return choice, "selected"
    parent = str(PurePosixPath(rel).parent)
    prefix = "" if parent in ("", ".") else parent + "/"
    candidates = [
        row
        for row in video_rows
        if str(row.get("group_id") or "") == group_id
        and not row.get("special_folder")
        and str(row.get("rel_path") or "").startswith(prefix)
    ]
    works = Counter(
        str((row.get("identify") or {}).get("work_id") or "")
        for row in candidates
        if isinstance(row.get("identify"), dict)
    )
    for candidate_work, _ in works.most_common():
        if not candidate_work or not isinstance(season_state, dict):
            continue
        info = season_state.get(candidate_work)
        if isinstance(info, dict):
            choice = info.get("choice")
            if isinstance(choice, int) and choice >= 0:
                return choice, "selected"
    seasons = Counter(
        row.get("season")
        for row in candidates
        if isinstance(row.get("season"), int) and row.get("season") > 0
    )
    if seasons:
        return int(seasons.most_common(1)[0][0]), "file"
    return None, "none"


def _apply_folder_conflicts(
    results: list[dict],
    settings: dict,
    scan_payload: dict,
    video_rows: list[dict],
    season_state: dict,
    exists_cache: ExistsCache | None = None,
) -> None:
    """只处理“多个素材文件夹要搬到同一个目标”的情况。"""
    mode = str(settings.get("execution.special_folder_conflict") or "season")
    pattern = str(settings.get("naming.special_folder_suffix") or "{name} {source_season}")
    groups: dict[str, list[dict]] = {}
    for item in results:
        if item.get("category") != "folder" or item.get("action") != "rename":
            continue
        if not item.get("new_path"):
            continue
        groups.setdefault(str(item["new_path"]).lower(), []).append(item)

    for items in groups.values():
        if len(items) < 2:
            continue
        if mode == "merge":
            for item in items:
                item["messages"] = list(item.get("messages") or []) + [
                    "与其他季的同名素材文件夹合并到同一目录"
                ]
            continue
        used: set[str] = set()
        for item in sorted(items, key=lambda row: str(row.get("entry_id") or "")):
            target = Path(str(item["new_path"]))
            rel = _folder_entry_rel(item)
            group_id = str(item.get("group_id") or "")
            decision = (scan_payload.get("special_decisions") or {}).get(f"{group_id}:{rel}")
            work_id = str((decision or {}).get("work_id") or "") if isinstance(decision, dict) else ""
            season, _source = _folder_source_season(
                rel, group_id, video_rows, season_state, work_id
            )
            messages = list(item.get("messages") or [])
            if season is None:
                season = 0
                messages.append("没识别到季号，先用 S00 兜底，请手动确认")
            leaf = _safe_component(_render_folder_suffix(pattern, target.name, season), settings)
            if not leaf:
                leaf = _safe_component(f"{target.name} S{season:02d}", settings)
            candidate = leaf
            index = 2
            while candidate.lower() in used:
                candidate = f"{leaf} {index}"
                index += 1
            used.add(candidate.lower())
            new_target = target.parent / candidate
            item["new_path"] = str(new_target)
            item["new_name"] = candidate
            exists = (
                exists_cache.exists(new_target)
                if exists_cache is not None
                else new_target.exists()
            )
            item["status"] = "warning" if exists else "ok"
            if item["status"] == "warning":
                messages.append("目标已存在")
            messages.append("同名的素材文件夹已按季号区分")
            item["messages"] = messages


def _compute_show_roots(
    video_rows: list[dict],
    built: dict[str, dict],
    specials_name: str,
    special_video_policy: str,
    settings: dict | None = None,
) -> tuple[
    dict[tuple[str, str], Path],
    dict[tuple[str, str], Path],
    dict[tuple[str, str], Counter[str]],
]:
    """按第一层目录 / 父目录 / 作品 id 汇总视频最终落到的作品根目录。"""
    work_roots: dict[tuple[str, str], Counter[str]] = {}
    parent_roots: dict[tuple[str, str], Counter[str]] = {}
    work_roots_by_work: dict[tuple[str, str], Counter[str]] = {}
    for row in video_rows:
        if row.get("special_folder") and special_video_policy == "root":
            # A 模式下这些视频随特典目录整体搬走，不拿来推断作品根目录
            continue
        item = built.get(row["id"])
        if not item or item.get("status") == "error" or not item.get("new_path"):
            continue
        group_id = str(row.get("group_id") or "")
        key, _ = _split_rel(str(row.get("rel_path") or ""))
        root = _show_root(Path(item["new_path"]), specials_name, settings)
        root_str = str(root)
        work_roots.setdefault((group_id, key), Counter())[root_str] += 1
        parent_roots.setdefault((group_id, str(row.get("parent") or "")), Counter())[root_str] += 1
        ident = row.get("identify") if isinstance(row.get("identify"), dict) else {}
        work_id = str(ident.get("work_id") or "")
        if work_id:
            work_roots_by_work.setdefault((group_id, work_id), Counter())[root_str] += 1

    show_roots = {key: Path(votes.most_common(1)[0][0]) for key, votes in work_roots.items()}
    sibling_roots = {key: Path(votes.most_common(1)[0][0]) for key, votes in parent_roots.items()}
    return show_roots, sibling_roots, work_roots_by_work


def _build_folder_rows(
    scan_payload: dict,
    video_rows: list[dict],
    built: dict[str, dict],
    groups: dict[str, dict],
    settings: dict,
    specials_name: str,
    special_video_policy: str,
    asset_enabled: bool,
    restrict_folders: bool,
    allowed_folders: set[str],
    work_roots_by_work: dict[tuple[str, str], Counter[str]],
    asset_target_fn: Callable[[dict], tuple[Path | None, str]],
    exists_cache: ExistsCache,
) -> list[dict]:
    """为被忽略目录（OVA / 特典 / 杂项素材目录）生成预览移动行。"""
    ignored = scan_payload.get("ignored_dirs") or []
    if not ignored:
        return []

    ignored_set = {
        (str(entry.get("group_id") or ""), str(entry.get("path") or "").strip("/"))
        for entry in ignored
        if isinstance(entry, dict) and str(entry.get("path") or "").strip("/")
    }

    # 选项 B：记录每个特典目录里被单独抽进 Season 00 的视频路径（按祖先前缀 O(depth) 查找）
    extracted_by_folder: dict[tuple[str, str], list[str]] = {}
    if special_video_policy == "season":
        for row in video_rows:
            if not row.get("special_folder"):
                continue
            gid = str(row.get("group_id") or "")
            rel_parts = str(row.get("rel_path") or "").split("/")
            for depth in range(1, len(rel_parts)):
                candidate = (gid, "/".join(rel_parts[:depth]))
                if candidate in ignored_set:
                    extracted_by_folder.setdefault(candidate, []).append(str(row["path"]))

    # 预先按组整理有效视频的 rel_parts 与作品根目录，避免每个素材目录都重复拆路径
    videos_by_group: dict[str, list[tuple[list[str], Path]]] = {}
    for row in video_rows:
        if row.get("special_folder") and special_video_policy == "root":
            continue
        item = built.get(row["id"])
        if not item or item.get("status") == "error" or not item.get("new_path"):
            continue
        gid = str(row.get("group_id") or "")
        videos_by_group.setdefault(gid, []).append(
            (
                _rel_parts(str(row.get("rel_path") or "")),
                _show_root(Path(item["new_path"]), specials_name, settings),
            )
        )

    def folder_target(rel: str, group_id: str) -> Path | None:
        parts = _rel_parts(rel)
        best_common = 0
        best_root: Path | None = None
        for other, root in videos_by_group.get(group_id, ()):
            limit = min(len(parts), len(other))
            common = 0
            while common < limit and parts[common] == other[common]:
                common += 1
            if common > best_common:
                best_common = common
                best_root = root
        if best_root is None:
            return None
        remainder = parts[best_common:]
        return best_root.joinpath(*remainder) if remainder else best_root

    special_decisions = scan_payload.get("special_decisions") or {}
    seen_ignored: set[tuple[str, str]] = set()
    folder_rows: list[dict] = []

    for entry in ignored:
        group_id = str(entry.get("group_id") or "")
        rel = str(entry.get("path") or "").strip("/")
        if not rel or (group_id, rel) in seen_ignored:
            continue
        seen_ignored.add((group_id, rel))
        if restrict_folders and f"{group_id}:{rel}" not in allowed_folders:
            continue
        # 目录套目录时只移动最外层（O(depth) 查祖先集合）
        rel_parts = rel.split("/")
        if any(
            (group_id, "/".join(rel_parts[:depth])) in ignored_set
            for depth in range(1, len(rel_parts))
        ):
            continue
        group = groups.get(group_id)
        base = Path(group["source"]) if group else Path(scan_payload.get("root") or get_media_root())
        original = base / rel
        if entry.get("reason") == "ova":
            folder_rows.append(
                {
                    "file_id": None,
                    "entry_id": f"d:{group_id}:{rel}",
                    "group_id": group_id,
                    "original_path": str(original),
                    "new_path": "",
                    "new_name": PurePosixPath(rel).name,
                    "kind": "asset",
                    "category": "folder",
                    "action": "skip",
                    "status": "skip",
                    "messages": ["OVA 目录按设置保持原处"],
                }
            )
            continue
        decision = special_decisions.get(f"{group_id}:{rel}") if isinstance(special_decisions, dict) else None
        if entry.get("reason") == "special" and not (
            isinstance(decision, dict) and decision.get("title")
        ):
            folder_rows.append(
                {
                    "file_id": None,
                    "entry_id": f"d:{group_id}:{rel}",
                    "group_id": group_id,
                    "original_path": str(original),
                    "new_path": "",
                    "new_name": PurePosixPath(rel).name,
                    "kind": "asset",
                    "category": "folder",
                    "action": "skip",
                    "status": "skip",
                    "messages": [
                        "特典目录还没有确认归属，默认保持原地（可在「匹配作品」页的未归属区确认）"
                    ],
                }
            )
            continue
        if entry.get("reason") == "special" and isinstance(decision, dict):
            votes = work_roots_by_work.get((group_id, str(decision.get("work_id") or "")))
            if votes:
                base_root = Path(votes.most_common(1)[0][0])
            else:
                base_root = Path(group["target"]) / _show_folder(
                    {"series": decision.get("title"), "year": decision.get("year")}, settings
                )
            remainder = _special_remainder(rel, str(decision.get("title") or ""))
            target = base_root / remainder
            item = _asset_row(original, target, "folder", asset_enabled, None, group_id, exists_cache)
            item["entry_id"] = f"d:{group_id}:{rel}"
            item["messages"].append("按你确认的特典归属移动到作品文件夹")
            item["extracted_paths"] = extracted_by_folder.get((group_id, rel), [])
            item["marker_after_move"] = True
            folder_rows.append(item)
            continue

        target = folder_target(rel, group_id)
        note = ""
        if target is None:
            target, note = asset_target_fn({"rel_path": rel, "group_id": group_id})
        if target is None:
            folder_rows.append(
                {
                    "file_id": None,
                    "entry_id": f"d:{group_id}:{rel}",
                    "group_id": group_id,
                    "original_path": str(original),
                    "new_path": "",
                    "new_name": PurePosixPath(rel).name,
                    "kind": "asset",
                    "category": "folder",
                    "action": "skip",
                    "status": "skip",
                    "messages": [note],
                }
            )
            continue
        item = _asset_row(original, target, "folder", asset_enabled, None, group_id, exists_cache)
        item["entry_id"] = f"d:{group_id}:{rel}"
        if note:
            item["messages"].append(note)
        folder_rows.append(item)

    return folder_rows
