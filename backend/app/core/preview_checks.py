"""预览校验与质量提醒：重复集、目标路径撞名、可疑字幕组名与特典编号提示。"""

from __future__ import annotations

from collections import Counter

from .duplicates import describe_groups
from .parser import title_looks_grouped


def _apply_duplicate_decisions(
    video_rows: list[dict],
    built: dict[str, dict],
    decisions: object,
    special_video_policy: str,
) -> list[dict]:
    """重复集检测：没有处理选择时标红并阻止执行；用户选择后按选择跳过或放行。"""
    duplicate_rows = [
        row
        for row in video_rows
        if not (row.get("special_folder") and special_video_policy == "root")
    ]
    duplicate_info = describe_groups(
        duplicate_rows, decisions if isinstance(decisions, dict) else {}
    )
    for duplicate in duplicate_info:
        decision = duplicate.get("decision") or {}
        for info in duplicate.get("files") or []:
            item = built.get(str(info.get("file_id") or ""))
            if item is None:
                continue
            info["status"] = item.get("status")
            if info.get("excluded"):
                item["status"] = "skip"
                item["action"] = "skip"
                item["messages"] = ["已按你的选择排除（重复集）"]
                continue
            if not decision:
                item["status"] = "error"
                item["messages"] = list(item.get("messages") or []) + [
                    f"重复集（{duplicate.get('kind_label')}）：{duplicate.get('reason')}。"
                    "请在预览上方的「重复集」里选择处理方式；"
                    "如果这些文件是不同清晰度或版本，可以在模板里加入 {resolution} 或 {group} 区分。"
                ]
            elif str(decision.get("action") or "") == "keep_all":
                item["messages"] = list(item.get("messages") or []) + [
                    "重复集：你选择了全部保留；如果目标路径撞名，"
                    "请在模板里加入 {resolution} 或 {group} 等能区分的变量"
                ]
            else:
                item["messages"] = list(item.get("messages") or []) + [
                    "重复集：已按你的选择保留这一份"
                ]
    return duplicate_info


def _mark_target_collisions(results: list[dict]) -> None:
    """多个文件算出同一个目标路径时标为冲突错误，禁止静默覆盖。"""
    duplicate_paths = Counter(
        item["new_path"]
        for item in results
        if item.get("new_path")
        and item.get("action") == "rename"
        and item.get("category") != "folder"
    )
    for item in results:
        if item.get("category") == "folder":
            continue
        if item.get("new_path") and duplicate_paths[item["new_path"]] > 1:
            item["status"] = "error"
            item["messages"] = list(item["messages"]) + ["多个文件映射到同一目标路径"]


def _quality_warnings(results: list[dict], video_rows: list[dict], templates: dict) -> None:
    """预览里的可疑提示：只提醒，不改名、不改状态。"""
    by_id = {str(row.get("id")): row for row in video_rows}

    def add(item: dict, message: str) -> None:
        messages = list(item.get("messages") or [])
        if message not in messages:
            messages.append(message)
        item["messages"] = messages

    buckets: dict[tuple[str, str, str, str], list[tuple[dict, dict]]] = {}
    for item in results:
        if item.get("category") != "video":
            continue
        row = by_id.get(str(item.get("file_id")))
        if not row:
            continue
        fields = row.get("fields") or {}
        if row.get("kind") == "special" and item.get("action") == "rename":
            season = str(fields.get("source_season") or row.get("season") or "")
            key = (
                str(row.get("group_id") or ""),
                str(row.get("title") or "").strip().lower(),
                season,
                str(row.get("special_type") or ""),
            )
            buckets.setdefault(key, []).append((row, item))
        if item.get("action") != "rename":
            continue
        title = str(row.get("title") or "").strip()
        if title_looks_grouped(title):
            add(item, f"标题可能含字幕组名，请确认：「{title}」")
        version = fields.get("version")
        pattern = str((templates.get(row.get("kind")) or {}).get("pattern") or "")
        if version not in (None, "") and "{version}" not in pattern:
            add(
                item,
                f"识别到版本 v{version}，但当前模板没有使用 {{version}}，新名字会丢失版本信息",
            )

    for key, pairs in buckets.items():
        type_name = key[3] or "特典"
        if len(pairs) <= 1:
            continue
        numbers = [
            row.get("special_no")
            for row, _ in pairs
            if isinstance(row.get("special_no"), int) and not isinstance(row.get("special_no"), bool)
        ]
        if not numbers:
            continue
        if len(set(numbers)) != len(numbers):
            for _, item in pairs:
                add(item, f"同类特典编号重复（{type_name}），请确认后再执行")
        if len(numbers) != len(pairs) or sorted(numbers) != list(range(1, len(pairs) + 1)):
            shown = "、".join(str(value) for value in sorted(numbers))
            for _, item in pairs:
                add(item, f"同类特典编号不连续（{type_name}：{shown}），请确认后再执行")
